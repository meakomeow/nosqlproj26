import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.db.clients import Databases
from app.db.init_db import init_mongo
from app.dependencies import require_database_ready
from app.errors import install_error_handlers
from app.repositories.session_store import SessionStore
from app.repositories.user_repository import UserRepository
from app.repositories.event_store import init_clickhouse
from app.routers import account, auth, cinemas, health, movies, orders, reports, reviews, schedule, seats, tickets, users
from app.services.auth_service import AuthService
from app.services.event_recorder import wait_for_pending_events

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

SETUP_RETRY_MAX_SECONDS = 30


async def prepare_databases(dbs: Databases) -> None:
    """Apply validators and indexes, create the events table and the development admin."""
    await init_mongo(dbs.mongo)
    try:
        await init_clickhouse(settings)
    except Exception:
        # Analytics are optional: the API works without them, events are dropped meanwhile.
        log.exception("ClickHouse setup failed; events won't be recorded until it's back")
    if settings.dev_admin_email:
        if not settings.dev_admin_password:
            log.warning("DEV_ADMIN_EMAIL is set but DEV_ADMIN_PASSWORD is empty; not creating the admin")
            return
        auth_service = AuthService(UserRepository(dbs.mongo), SessionStore(dbs.redis, settings.session_ttl_seconds))
        await auth_service.ensure_admin(settings.dev_admin_email, settings.dev_admin_password)


async def retry_setup(app: FastAPI) -> None:
    """Keep trying database setup until it succeeds, waiting longer after each failure."""
    delay = 1
    while True:
        await asyncio.sleep(delay)
        try:
            await prepare_databases(app.state.dbs)
        except Exception:
            delay = min(delay * 2, SETUP_RETRY_MAX_SECONDS)
            log.exception("Database setup failed again; retrying in %s s", delay)
        else:
            app.state.db_ready = True
            log.info("Database setup done; the API is ready")
            return


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.dbs = Databases(settings)
    app.state.db_ready = False
    retry_task = None
    try:
        await prepare_databases(app.state.dbs)
        app.state.db_ready = True
    except Exception:
        # Until validators and unique indexes are in place, a write could store invalid or
        # duplicate data that later stops the indexes from being built. So every route except
        # /health answers 503 until setup succeeds, and setup is retried in the background.
        log.exception("Database setup failed; is MongoDB running? Retrying in the background")
        retry_task = asyncio.create_task(retry_setup(app))
    yield
    if retry_task is not None:
        retry_task.cancel()
        with suppress(asyncio.CancelledError):
            await retry_task
    await wait_for_pending_events(timeout=5)
    await app.state.dbs.close()


app = FastAPI(
    title="Cinema API",
    description="Cinema chain booking system: schedules, seat holds, tickets, reviews and analytics.",
    version="0.10.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

install_error_handlers(app)

app.include_router(health.router)
API_ROUTERS = (auth, users, account, cinemas, movies, schedule, seats, orders, tickets, reviews, reports)
for module in API_ROUTERS:
    app.include_router(module.router, dependencies=[Depends(require_database_ready)])
