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
from app.repositories.hall_repository import HallRepository
from app.repositories.movie_repository import MovieRepository
from app.repositories.response_cache import ResponseCache
from app.repositories.screening_repository import ScreeningRepository
from app.repositories.session_store import SessionStore
from app.repositories.user_repository import UserRepository
from app.services.auth_service import AuthService
from app.services.catalog_service import CatalogService
from app.services.schedule_service import ScheduleService

_bearer = HTTPBearer(auto_error=False, description="Session token from POST /auth/login")


def require_database_ready(request: Request) -> None:
    """503 until startup has applied the validators and indexes (see ``app.main.lifespan``)."""
    if not request.app.state.db_ready:
        raise ServiceUnavailable("The database isn't ready yet; try again shortly", code="database_not_ready")


def get_dbs(request: Request) -> Databases:
    return request.app.state.dbs


def get_auth_service(dbs: Annotated[Databases, Depends(get_dbs)]) -> AuthService:
    return AuthService(UserRepository(dbs.mongo), SessionStore(dbs.redis, settings.session_ttl_seconds))


def get_cache(dbs: Annotated[Databases, Depends(get_dbs)]) -> ResponseCache:
    return ResponseCache(dbs.redis, settings.cache_ttl_seconds)


def get_catalog_service(
    dbs: Annotated[Databases, Depends(get_dbs)], cache: Annotated[ResponseCache, Depends(get_cache)]
) -> CatalogService:
    db = dbs.mongo
    return CatalogService(CinemaRepository(db), HallRepository(db), MovieRepository(db), ScreeningRepository(db), cache)


def get_schedule_service(
    dbs: Annotated[Databases, Depends(get_dbs)], cache: Annotated[ResponseCache, Depends(get_cache)]
) -> ScheduleService:
    db = dbs.mongo
    return ScheduleService(
        ScreeningRepository(db),
        MovieRepository(db),
        HallRepository(db),
        CinemaRepository(db),
        cache,
        ZoneInfo(settings.timezone),
    )


async def get_token(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]) -> str:
    if credentials is None:
        raise Unauthorized("Log in first", code="not_logged_in")
    return credentials.credentials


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
Admin = Annotated[User, Depends(require_role(Role.ADMIN))]
Auth = Annotated[AuthService, Depends(get_auth_service)]
Cache = Annotated[ResponseCache, Depends(get_cache)]
Catalog = Annotated[CatalogService, Depends(get_catalog_service)]
Schedule = Annotated[ScheduleService, Depends(get_schedule_service)]
