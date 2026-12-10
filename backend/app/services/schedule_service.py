from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from bson import ObjectId

from app.domain.catalog import Cinema, Format, Hall, Movie, SeatType
from app.domain.errors import Conflict
from app.domain.screening import Screening
from app.repositories.cinema_repository import CinemaRepository
from app.repositories.hall_repository import HallRepository
from app.repositories.movie_repository import MovieRepository
from app.repositories.order_repository import OrderRepository
from app.repositories.response_cache import ResponseCache
from app.repositories.screening_repository import ScreeningRepository
from app.services.event_recorder import EventRecorder

# How far ahead a movie page lists screenings.
MOVIE_PAGE_DAYS = 14


@dataclass
class NewScreening:
    movie_id: ObjectId
    hall_id: ObjectId
    starts_at: datetime
    format: Format
    language: str
    subtitles: str | None
    prices: dict[SeatType, Decimal]


@dataclass
class ScheduleEntry:
    """A screening with what a schedule shows about it."""

    screening: Screening
    movie: Movie
    cinema: Cinema
    hall: Hall


class ScheduleService:
    """Screenings, the schedule and movie pages (FR3, FR4)."""

    def __init__(
        self,
        screenings: ScreeningRepository,
        movies: MovieRepository,
        halls: HallRepository,
        cinemas: CinemaRepository,
        orders: OrderRepository,
        cache: ResponseCache,
        timezone: ZoneInfo,
        events: EventRecorder | None = None,
    ) -> None:
        self.screenings = screenings
        self.movies = movies
        self.halls = halls
        self.cinemas = cinemas
        self.orders = orders
        self.cache = cache
        self.timezone = timezone
        self.events = events or EventRecorder.disabled()

    async def create_screening(self, new: NewScreening) -> Screening:
        movie = await self.movies.get(new.movie_id)
        hall = await self.halls.get(new.hall_id)
        screening = Screening.plan(
            movie=movie,
            hall=hall,
            starts_at=new.starts_at,
            format=new.format,
            language=new.language,
            subtitles=new.subtitles,
            prices=new.prices,
            now=datetime.now(UTC),
        )
        # Before the insert, so a layout change racing this screening sees it (CatalogService._update_seats).
        await self.halls.note_screening_added(hall.id)
        try:
            # The unique index {hall_id, slots} rejects an overlap, even between parallel requests.
            await self.screenings.insert(screening)
        except Conflict as exc:
            clashes = await self.screenings.find_overlapping(hall.id, screening.slots)
            exc.details = {
                "conflicting_screenings": [
                    {"id": str(s.id), "starts_at": s.starts_at.isoformat(), "ends_at": s.ends_at.isoformat()}
                    for s in clashes
                ]
            }
            raise
        await self.cache.clear()
        self.events.screening_scheduled(screening, hall)
        return screening

    async def get_screening(self, screening_id: ObjectId) -> Screening:
        return await self.screenings.get(screening_id)

    async def cancel_screening(self, screening_id: ObjectId) -> Screening:
        """Cancel a screening that hasn't started and refund all its paid orders (FR3).

        Two writes on two collections without a transaction: if the API stopped between them,
        the orders would stay paid. A checkout that races the cancel refunds its own order
        (see OrderService.checkout), so no paid order is left once both finish.
        """
        now = datetime.now(UTC)
        screening = await self.screenings.cancel(screening_id, now)
        # Read first, only for the analytics events: the refund itself is one update_many.
        to_refund = await self.orders.paid_for_screening(screening_id)
        await self.orders.refund_screening(screening_id, now)
        await self.cache.clear()
        self.events.screening_cancelled(screening)
        for order in to_refund:
            self.events.refund(order)
        return screening

    def today(self) -> date:
        return datetime.now(self.timezone).date()

    async def schedule(
        self, day: date, *, cinema_id: ObjectId | None = None, movie_id: ObjectId | None = None
    ) -> list[ScheduleEntry]:
        """Scheduled screenings that start on ``day`` in the cinemas' time zone."""
        start = datetime.combine(day, time(), tzinfo=self.timezone)
        end = datetime.combine(day + timedelta(days=1), time(), tzinfo=self.timezone)
        screenings = await self.screenings.find_scheduled(
            starts_from=start.astimezone(UTC),
            starts_before=end.astimezone(UTC),
            cinema_id=cinema_id,
            movie_id=movie_id,
        )
        return await self._entries(screenings)

    async def movie_page(self, movie_id: ObjectId) -> tuple[Movie, list[ScheduleEntry]]:
        """A movie and its screenings in the next ``MOVIE_PAGE_DAYS`` days."""
        movie = await self.movies.get(movie_id)
        now = datetime.now(UTC)
        screenings = await self.screenings.find_scheduled(
            starts_from=now, starts_before=now + timedelta(days=MOVIE_PAGE_DAYS), movie_id=movie_id
        )
        return movie, await self._entries(screenings)

    async def _entries(self, screenings: list[Screening]) -> list[ScheduleEntry]:
        # One query per collection, not one per screening.
        movies = await self.movies.find_by_ids({s.movie_id for s in screenings})
        halls = await self.halls.find_by_ids({s.hall_id for s in screenings})
        cinemas = await self.cinemas.find_by_ids({s.cinema_id for s in screenings})
        return [
            ScheduleEntry(screening=s, movie=movies[s.movie_id], cinema=cinemas[s.cinema_id], hall=halls[s.hall_id])
            for s in screenings
            if s.movie_id in movies and s.cinema_id in cinemas and s.hall_id in halls
        ]
