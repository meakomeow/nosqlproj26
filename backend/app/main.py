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
from app.repositories.movie_repository import MovieRepository
from app.repositories.movie_search import MovieSearchIndex
from app.routers import account, auth, cinemas, health, movies, orders, reports, reviews, schedule, seats, tickets, users
from app.schemas.common import ErrorResponse
from app.services.auth_service import AuthService
from app.services.event_recorder import wait_for_pending_events

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

SETUP_RETRY_MAX_SECONDS = 30


async def prepare_databases(dbs: Databases) -> None:
    """Apply validators and indexes, create the events table and the development admin."""
    await init_mongo(dbs.mongo)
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


async def prepare_clickhouse() -> None:
    """Create the events table early. Analytics are optional, so this never holds up startup:
    it runs in the background, and the table is also created on first use if this fails."""
    try:
        await init_clickhouse(settings)
    except Exception:
        log.exception("ClickHouse setup failed; events won't be recorded until it's back")


async def prepare_search(dbs: Databases) -> None:
    """Create and fill the movie search index early. Like analytics, search is optional and
    Elasticsearch starts slowly, so this runs in the background and is retried on first use."""
    try:
        await MovieSearchIndex(dbs.search, settings.elasticsearch_index, MovieRepository(dbs.mongo)).ensure()
    except Exception as exc:
        log.warning("Search index setup failed (%s); it's retried on the first search", type(exc).__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.dbs = Databases(settings)
    app.state.db_ready = False
    retry_task = None
    clickhouse_task = asyncio.create_task(prepare_clickhouse())
    search_task = asyncio.create_task(prepare_search(app.state.dbs))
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
    for task in (clickhouse_task, search_task):
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
    await wait_for_pending_events(timeout=5)
    await app.state.dbs.close()


DESCRIPTION = """
Booking system for a chain of cinemas: schedules, seat holds, tickets, reviews, analytics and movie search.

**Trying it out.** Seed the demo data (`docker compose exec backend python -m scripts.seed --reset`), call
`POST /auth/login` with one of the accounts below, press **Authorize** and paste the `access_token`.

| Account | Password | Can |
|---|---|---|
| `customer@example.com` | `demo12345` | buy, refund, review |
| `staff@example.com` | `demo12345` | also scan tickets |
| `admin@example.com` | `admin12345` | also manage the catalogue and see reports |

**Errors** all look like `{"error": {"code": "...", "message": "...", "details": ...}}`. Programs should check
`code`: each endpoint lists the codes it can return.

**Editing** a cinema, hall or movie needs the `version` you read. If someone saved in between, you get
`409 version_conflict` instead of overwriting their change.
"""

TAGS = [
    {"name": "auth", "description": "Accounts and sessions. A session token lasts 7 days, or until you log out (FR1)."},
    {"name": "schedule", "description": "What's on: the day's schedule and movie pages, cached in Redis (FR3, FR4)."},
    {"name": "seats", "description": "Seat map and 10-minute seat holds in Redis (FR5)."},
    {"name": "orders", "description": "Checkout with promo codes, tickets with QR codes and refunds (FR6, FR7)."},
    {"name": "reviews", "description": "Ratings and reviews by people whose ticket was scanned (FR9)."},
    {"name": "account", "description": "Your watchlist and a download of your data (FR10, FR11)."},
    {"name": "users", "description": "Your profile, and roles for admins."},
    {"name": "cinemas", "description": "Cinemas and halls with their seat layouts (FR2)."},
    {"name": "movies", "description": "The movie catalogue (FR2) and full-text search in Elasticsearch (FR13)."},
    {"name": "staff", "description": "Ticket scanning at the entrance, for staff and admins (FR8)."},
    {"name": "reports", "description": "Analytics from ClickHouse, for admins. Cached for 60 seconds (FR12)."},
    {"name": "admin", "description": "Everything only admins can do, also listed under its own topic."},
    {"name": "health", "description": "Whether the databases answer. Works before setup has finished."},
]

app = FastAPI(
    title="Cinema API",
    description=DESCRIPTION.strip(),
    version="0.13.0",
    openapi_tags=TAGS,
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
    app.include_router(
        module.router,
        dependencies=[Depends(require_database_ready)],
        responses={503: {"model": ErrorResponse, "description": "Database setup isn't done yet (`database_not_ready`)"}},
    )
