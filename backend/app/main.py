import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.db.clients import Databases
from app.db.init_db import init_mongo
from app.errors import install_error_handlers
from app.repositories.session_store import SessionStore
from app.repositories.user_repository import UserRepository
from app.routers import auth, health, users
from app.services.auth_service import AuthService

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)


async def prepare_databases(dbs: Databases) -> None:
    """Apply validators and indexes, and create the development admin."""
    await init_mongo(dbs.mongo)
    if settings.dev_admin_email:
        auth_service = AuthService(UserRepository(dbs.mongo), SessionStore(dbs.redis, settings.session_ttl_seconds))
        await auth_service.ensure_admin(settings.dev_admin_email, settings.dev_admin_password)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.dbs = Databases(settings)
    try:
        await prepare_databases(app.state.dbs)
    except Exception:
        # Keep the API up so /health can show which database is down.
        log.exception("Database setup failed; is MongoDB running?")
    yield
    await app.state.dbs.close()


app = FastAPI(
    title="Cinema API",
    description="Cinema chain booking system: schedules, seat holds, tickets, reviews and analytics.",
    version="0.2.0",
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
app.include_router(auth.router)
app.include_router(users.router)
