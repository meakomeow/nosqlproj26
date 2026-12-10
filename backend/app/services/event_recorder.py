import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from bson import ObjectId

from app.domain.catalog import Hall
from app.domain.event import Event, EventType
from app.domain.order import Order
from app.domain.screening import Screening
from app.domain.user import User
from app.repositories.event_store import EventStore
from app.repositories.hall_repository import HallRepository
from app.repositories.movie_repository import MovieRepository
from app.repositories.screening_repository import ScreeningRepository

log = logging.getLogger(__name__)

# Recording tasks still running. asyncio keeps only weak references to tasks, so without
# this set a task could be garbage-collected before it finishes.
_pending: set[asyncio.Task] = set()

Fields = dict[str, Any] | Awaitable[dict[str, Any]]


class EventRecorder:
    """Records what users do as analytics events in ClickHouse (FR12).

    Services call it after an action succeeded. Each event is written by a background task, so
    looking up its details and writing it never slows down or fails the request: if ClickHouse
    is down, the event is logged and dropped, because a missing event is better than a lost sale.
    """

    def __init__(
        self,
        store: Callable[[], Awaitable[EventStore]] | None,
        movies: MovieRepository | None = None,
        halls: HallRepository | None = None,
        screenings: ScreeningRepository | None = None,
    ) -> None:
        self._store = store
        self.movies = movies
        self.halls = halls
        self.screenings = screenings

    @classmethod
    def disabled(cls) -> "EventRecorder":
        """A recorder that records nothing, for code that runs without analytics."""
        return cls(None)

    def _record(self, event_type: EventType, user: User | None = None, fields: Fields | None = None, **extra: Any) -> None:
        if self._store is None:
            if inspect.iscoroutine(fields):
                fields.close()  # never awaited; close it to avoid a warning
            return
        time = datetime.now(UTC)
        task = asyncio.create_task(self._write(event_type, time, user, fields, extra))
        _pending.add(task)
        task.add_done_callback(_pending.discard)

    async def _write(
        self, event_type: EventType, time: datetime, user: User | None, fields: Fields | None, extra: dict[str, Any]
    ) -> None:
        try:
            looked_up = (await fields if inspect.isawaitable(fields) else fields) or {}
            user_fields = {"user_id": str(user.id), "user_birth_year": user.birth_year} if user else {}
            event = Event(type=event_type, time=time, **user_fields, **looked_up, **extra)
            await (await self._store()).add(event)
        except Exception:
            log.warning("Couldn't record a %s event", event_type, exc_info=True)

    async def _screening_fields(self, screening: Screening, hall: Hall | None = None) -> dict[str, Any]:
        """What reports need to know about a screening, looked up once, at write time."""
        movie = await self.movies.find_by_id(screening.movie_id) if self.movies else None
        if hall is None and self.halls:
            hall = await self.halls.find_by_id(screening.hall_id)
        return {
            "movie_id": str(screening.movie_id),
            "genres": movie.genres if movie else [],
            "cinema_id": str(screening.cinema_id),
            "hall_id": str(screening.hall_id),
            "hall_capacity": hall.seat_count if hall else 0,
            "screening_id": str(screening.id),
            "screening_starts_at": screening.starts_at,
        }

    async def _order_fields(self, order: Order, screening: Screening | None = None, hall: Hall | None = None) -> dict[str, Any]:
        if screening is None and self.screenings:
            screening = await self.screenings.find_by_id(order.screening_id)
        fields = await self._screening_fields(screening, hall) if screening else {"screening_id": str(order.screening_id)}
        return {
            **fields,
            "order_id": str(order.id),
            "tickets": len(order.tickets),
            "seat_types": [t.seat_type.value for t in order.tickets],
            "amount": order.total,
        }

    # Accounts

    def registration(self, user: User) -> None:
        self._record(EventType.REGISTRATION, user)

    def login(self, user: User) -> None:
        self._record(EventType.LOGIN, user)

    # Browsing

    def movie_view(self, movie_id: str, genres: list[str], user: User | None) -> None:
        self._record(EventType.MOVIE_VIEW, user, movie_id=movie_id, genres=genres)

    def schedule_view(self, user: User | None, cinema_id: ObjectId | None, movie_id: ObjectId | None) -> None:
        self._record(
            EventType.SCHEDULE_VIEW,
            user,
            cinema_id=str(cinema_id) if cinema_id else "",
            movie_id=str(movie_id) if movie_id else "",
        )

    # Booking

    def seat_hold(self, screening: Screening, hall: Hall, seat_type: str, user_id: ObjectId) -> None:
        self._record(
            EventType.SEAT_HOLD,
            fields=self._screening_fields(screening, hall),
            user_id=str(user_id),
            tickets=1,
            seat_types=[seat_type],
        )

    def purchase(self, order: Order, screening: Screening, hall: Hall, user: User) -> None:
        self._record(EventType.PURCHASE, user, self._order_fields(order, screening, hall))

    def refund(self, order: Order) -> None:
        self._record(EventType.REFUND, fields=self._order_fields(order), user_id=str(order.user_id))

    def ticket_scan(self, order: Order, screening: Screening) -> None:
        self._record(
            EventType.TICKET_SCAN,
            fields=self._screening_fields(screening),
            user_id=str(order.user_id),
            order_id=str(order.id),
            tickets=1,
        )

    # Schedule

    def screening_scheduled(self, screening: Screening, hall: Hall) -> None:
        self._record(EventType.SCREENING_SCHEDULED, fields=self._screening_fields(screening, hall))

    def screening_cancelled(self, screening: Screening) -> None:
        self._record(EventType.SCREENING_CANCELLED, fields=self._screening_fields(screening))


async def wait_for_pending_events(timeout: float) -> None:
    """Let events still being written finish, for a clean shutdown."""
    if _pending:
        await asyncio.wait(set(_pending), timeout=timeout)
