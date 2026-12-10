from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.db.clients import Databases
from app.routers import health


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.dbs = Databases(settings)
    yield
    await app.state.dbs.close()


app = FastAPI(
    title="Cinema API",
    description="Cinema chain booking system: schedules, seat holds, tickets, reviews and analytics.",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router)
