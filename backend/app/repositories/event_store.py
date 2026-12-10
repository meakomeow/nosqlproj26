from datetime import UTC, datetime
from typing import Any

import clickhouse_connect
from clickhouse_connect.driver.asyncclient import AsyncClient
from clickhouse_connect.driver.exceptions import OperationalError

from app.config import Settings
from app.domain.event import Event

TABLE = "events"

# Errors that mean ClickHouse is down or not answering (not a bad query).
CLICKHOUSE_DOWN = (OperationalError, OSError, TimeoutError)
NO_TIME = datetime(1970, 1, 1, tzinfo=UTC)  # ClickHouse stand-in for "no screening start"

COLUMNS = [
    "event_time",
    "event_type",
    "user_id",
    "user_birth_year",
    "movie_id",
    "genres",
    "cinema_id",
    "hall_id",
    "hall_capacity",
    "screening_id",
    "screening_starts_at",
    "order_id",
    "tickets",
    "seat_types",
    "amount",
]

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS {table} (
    event_time          DateTime64(3, 'UTC'),
    event_type          LowCardinality(String),
    user_id             String,
    user_birth_year     UInt16,
    movie_id            String,
    genres              Array(LowCardinality(String)),
    cinema_id           String,
    hall_id             String,
    hall_capacity       UInt16,
    screening_id        String,
    screening_starts_at DateTime64(3, 'UTC'),
    order_id            String,
    tickets             UInt8,
    seat_types          Array(LowCardinality(String)),
    amount              Decimal(10, 2)
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(event_time)
ORDER BY (event_type, event_time)
"""

# Single events are buffered and written in batches by ClickHouse itself, instead of one
# small part per insert. The API doesn't wait for the flush: an event is not worth a slower request.
ASYNC_INSERT = {"async_insert": 1, "wait_for_async_insert": 0}


def client_options(settings: Settings, database: str) -> dict[str, Any]:
    """Options for every ClickHouse client the API opens."""
    return {
        "host": settings.clickhouse_host,
        "port": settings.clickhouse_port,
        "username": settings.clickhouse_user,
        "password": settings.clickhouse_password,
        "database": database,
        "connect_timeout": 2,
        # Without this, a ClickHouse that accepts the connection but doesn't answer would hold a
        # request (or a report) for the library's default of several minutes.
        "send_receive_timeout": settings.clickhouse_timeout_seconds,
        # One client serves many requests at once, and ClickHouse refuses parallel queries in one
        # session. 1.14 creates no session id by default; this keeps it that way across upgrades.
        "autogenerate_session_id": False,
    }


# Databases whose events table is known to exist, so it is created once per process.
_ready: set[str] = set()


async def ensure_clickhouse(settings: Settings) -> None:
    """Create the events table on first use, in case ClickHouse was down when the API started."""
    if settings.clickhouse_db not in _ready:
        await init_clickhouse(settings)


async def init_clickhouse(settings: Settings) -> None:
    """Create the database and the events table if they don't exist."""
    client = await clickhouse_connect.get_async_client(**client_options(settings, "default"))
    try:
        await client.command(f"CREATE DATABASE IF NOT EXISTS `{settings.clickhouse_db}`")
        await client.command(CREATE_TABLE.format(table=f"`{settings.clickhouse_db}`.{TABLE}"))
        _ready.add(settings.clickhouse_db)
    finally:
        await client.close()


def _row(event: Event) -> list[Any]:
    return [
        event.time,
        event.type.value,
        event.user_id,
        event.user_birth_year,
        event.movie_id,
        event.genres,
        event.cinema_id,
        event.hall_id,
        event.hall_capacity,
        event.screening_id,
        event.screening_starts_at or NO_TIME,
        event.order_id,
        event.tickets,
        event.seat_types,
        event.amount,
    ]


class EventStore:
    """The ClickHouse ``events`` table: the only code that reads or writes it."""

    def __init__(self, client: AsyncClient) -> None:
        self.client = client

    async def add(self, event: Event) -> None:
        await self.client.insert(TABLE, [_row(event)], column_names=COLUMNS, settings=ASYNC_INSERT)

    async def add_many(self, events: list[Event]) -> None:
        """A bulk insert (seed data): one regular insert, no async buffering needed."""
        if events:
            await self.client.insert(TABLE, [_row(e) for e in events], column_names=COLUMNS)

    async def rows(self, sql: str, parameters: dict[str, Any]) -> list[dict[str, Any]]:
        """Run a report query with bound ``{name:Type}`` parameters; rows as dicts."""
        result = await self.client.query(sql, parameters=parameters)
        return list(result.named_results())

    async def truncate(self) -> None:
        await self.client.command(f"TRUNCATE TABLE IF EXISTS {TABLE}")
