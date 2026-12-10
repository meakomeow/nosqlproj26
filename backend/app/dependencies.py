"""FastAPI dependencies: database clients, services and the current user.

Routers ask for what they need with ``Depends``; tests can override any of these.
"""

from collections.abc import Awaitable, Callable
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import settings
from app.db.clients import Databases
from app.domain.errors import Forbidden, ServiceUnavailable, Unauthorized
from app.domain.user import Role, User
from app.repositories.cinema_repository import CinemaRepository
from app.repositories.event_store import CLICKHOUSE_DOWN, EventStore, ensure_clickhouse
from app.repositories.hall_repository import HallRepository
from app.repositories.hold_store import HoldStore
from app.repositories.movie_repository import MovieRepository
from app.repositories.movie_search import MovieSearchIndex
from app.repositories.order_repository import OrderRepository
from app.repositories.promo_code_repository import PromoCodeRepository
from app.repositories.response_cache import REPORTS, ResponseCache
from app.repositories.review_repository import ReviewRepository
from app.repositories.screening_repository import ScreeningRepository
from app.repositories.session_store import SessionStore
from app.repositories.user_repository import UserRepository
from app.services.account_service import AccountService
from app.services.auth_service import AuthService
from app.services.catalog_service import CatalogService
from app.services.event_recorder import EventRecorder
from app.services.order_service import OrderService
from app.services.report_service import ReportService
from app.services.review_service import ReviewService
from app.services.schedule_service import ScheduleService
from app.services.seat_service import SeatService
from app.services.ticket_service import TicketService

_bearer = HTTPBearer(auto_error=False, description="Session token from POST /auth/login")


def require_database_ready(request: Request) -> None:
    """503 until startup has applied the validators and indexes (see ``app.main.lifespan``)."""
    if not request.app.state.db_ready:
        raise ServiceUnavailable("The database isn't ready yet; try again shortly", code="database_not_ready")


def get_dbs(request: Request) -> Databases:
    return request.app.state.dbs


def analytics_unavailable() -> ServiceUnavailable:
    return ServiceUnavailable("The analytics database isn't reachable; try again shortly", code="analytics_unavailable")


def event_store_of(dbs: Databases) -> Callable[[], Awaitable[EventStore]]:
    """Opens the ClickHouse connection only when an event is written or a report is read."""

    async def store() -> EventStore:
        try:
            await ensure_clickhouse(dbs.settings)
            return EventStore(await dbs.clickhouse())
        except CLICKHOUSE_DOWN as exc:
            raise analytics_unavailable() from exc

    return store


def get_events(dbs: Annotated[Databases, Depends(get_dbs)]) -> EventRecorder:
    db = dbs.mongo
    return EventRecorder(event_store_of(dbs), MovieRepository(db), HallRepository(db), ScreeningRepository(db))


def get_auth_service(
    dbs: Annotated[Databases, Depends(get_dbs)], events: Annotated[EventRecorder, Depends(get_events)]
) -> AuthService:
    return AuthService(UserRepository(dbs.mongo), SessionStore(dbs.redis, settings.session_ttl_seconds), events)


def get_cache(dbs: Annotated[Databases, Depends(get_dbs)]) -> ResponseCache:
    return ResponseCache(dbs.redis, settings.cache_ttl_seconds, {REPORTS: settings.report_cache_ttl_seconds})


def get_movie_search(dbs: Annotated[Databases, Depends(get_dbs)]) -> MovieSearchIndex:
    return MovieSearchIndex(dbs.search, settings.elasticsearch_index, MovieRepository(dbs.mongo))


def get_catalog_service(
    dbs: Annotated[Databases, Depends(get_dbs)],
    cache: Annotated[ResponseCache, Depends(get_cache)],
    search: Annotated[MovieSearchIndex, Depends(get_movie_search)],
) -> CatalogService:
    db = dbs.mongo
    return CatalogService(
        CinemaRepository(db), HallRepository(db), MovieRepository(db), ScreeningRepository(db), cache, search
    )


def get_schedule_service(
    dbs: Annotated[Databases, Depends(get_dbs)],
    cache: Annotated[ResponseCache, Depends(get_cache)],
    events: Annotated[EventRecorder, Depends(get_events)],
) -> ScheduleService:
    db = dbs.mongo
    return ScheduleService(
        ScreeningRepository(db),
        MovieRepository(db),
        HallRepository(db),
        CinemaRepository(db),
        OrderRepository(db),
        cache,
        ZoneInfo(settings.timezone),
        events,
    )


def get_hold_store(dbs: Annotated[Databases, Depends(get_dbs)]) -> HoldStore:
    return HoldStore(dbs.redis, settings.hold_ttl_seconds)


def get_seat_service(
    dbs: Annotated[Databases, Depends(get_dbs)],
    holds: Annotated[HoldStore, Depends(get_hold_store)],
    events: Annotated[EventRecorder, Depends(get_events)],
) -> SeatService:
    db = dbs.mongo
    return SeatService(ScreeningRepository(db), HallRepository(db), OrderRepository(db), holds, events)


def get_order_service(
    dbs: Annotated[Databases, Depends(get_dbs)],
    holds: Annotated[HoldStore, Depends(get_hold_store)],
    events: Annotated[EventRecorder, Depends(get_events)],
) -> OrderService:
    db = dbs.mongo
    return OrderService(
        ScreeningRepository(db), HallRepository(db), OrderRepository(db), PromoCodeRepository(db), holds, events
    )


def get_ticket_service(
    dbs: Annotated[Databases, Depends(get_dbs)], events: Annotated[EventRecorder, Depends(get_events)]
) -> TicketService:
    return TicketService(OrderRepository(dbs.mongo), ScreeningRepository(dbs.mongo), events)


def get_report_service(dbs: Annotated[Databases, Depends(get_dbs)]) -> ReportService:
    db = dbs.mongo
    return ReportService(
        event_store_of(dbs), MovieRepository(db), CinemaRepository(db), HallRepository(db), ZoneInfo(settings.timezone)
    )


def get_review_service(
    dbs: Annotated[Databases, Depends(get_dbs)], cache: Annotated[ResponseCache, Depends(get_cache)]
) -> ReviewService:
    db = dbs.mongo
    return ReviewService(
        ReviewRepository(db), MovieRepository(db), ScreeningRepository(db), OrderRepository(db), UserRepository(db), cache
    )


def get_account_service(dbs: Annotated[Databases, Depends(get_dbs)]) -> AccountService:
    db = dbs.mongo
    return AccountService(UserRepository(db), MovieRepository(db), OrderRepository(db), ReviewRepository(db))


async def get_token(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]) -> str:
    if credentials is None:
        raise Unauthorized("Log in first", code="not_logged_in")
    return credentials.credentials


async def get_optional_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    auth: Annotated[AuthService, Depends(get_auth_service)],
) -> User | None:
    """The logged-in user, or None for an anonymous request. A bad token is still a 401."""
    if credentials is None:
        return None
    return await auth.user_for_token(credentials.credentials)


async def get_viewer(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    auth: Annotated[AuthService, Depends(get_auth_service)],
) -> User | None:
    """Who is looking at a public page, only to record it in analytics.

    Unlike ``OptionalUser``, a bad or expired token is treated as anonymous: a public page must
    keep working for a browser that still sends an old token.
    """
    if credentials is None:
        return None
    try:
        return await auth.user_for_token(credentials.credentials)
    except Unauthorized:
        return None


async def get_current_user(
    token: Annotated[str, Depends(get_token)],
    auth: Annotated[AuthService, Depends(get_auth_service)],
) -> User:
    return await auth.user_for_token(token)


def require_role(*roles: Role) -> Callable[..., Awaitable[User]]:
    """A dependency that lets only users with one of ``roles`` through."""

    async def check(user: Annotated[User, Depends(get_current_user)]) -> User:
        if not user.has_role(*roles):
            raise Forbidden("You don't have access to this", code="wrong_role")
        return user

    return check


CurrentUser = Annotated[User, Depends(get_current_user)]
OptionalUser = Annotated[User | None, Depends(get_optional_user)]
Viewer = Annotated[User | None, Depends(get_viewer)]
Admin = Annotated[User, Depends(require_role(Role.ADMIN))]
Staff = Annotated[User, Depends(require_role(Role.STAFF, Role.ADMIN))]
Auth = Annotated[AuthService, Depends(get_auth_service)]
Cache = Annotated[ResponseCache, Depends(get_cache)]
Catalog = Annotated[CatalogService, Depends(get_catalog_service)]
Schedule = Annotated[ScheduleService, Depends(get_schedule_service)]
Seats = Annotated[SeatService, Depends(get_seat_service)]
Orders = Annotated[OrderService, Depends(get_order_service)]
Tickets = Annotated[TicketService, Depends(get_ticket_service)]
Reviews = Annotated[ReviewService, Depends(get_review_service)]
Account = Annotated[AccountService, Depends(get_account_service)]
Events = Annotated[EventRecorder, Depends(get_events)]
Reports = Annotated[ReportService, Depends(get_report_service)]
