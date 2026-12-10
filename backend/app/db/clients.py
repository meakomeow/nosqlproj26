"""Connections to MongoDB, Redis and ClickHouse, shared by the whole app.

Created in the FastAPI lifespan and stored on ``app.state`` so tests can swap them.
"""

import asyncio
from dataclasses import dataclass, field

import clickhouse_connect
from clickhouse_connect.driver.asyncclient import AsyncClient as ClickHouseClient
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase
from redis.asyncio import Redis

from app.config import Settings


@dataclass
class Databases:
    settings: Settings
    mongo_client: AsyncMongoClient = field(init=False)
    redis: Redis = field(init=False)
    _clickhouse: ClickHouseClient | None = field(default=None, init=False)
    _clickhouse_lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False)

    def __post_init__(self) -> None:
        # Mongo and Redis connect lazily, so the API starts even if they're down.
        # tz_aware: dates come back as UTC-aware datetimes, the same as the ones we write.
        self.mongo_client = AsyncMongoClient(self.settings.mongo_url, serverSelectionTimeoutMS=2000, tz_aware=True)
        self.redis = Redis.from_url(self.settings.redis_url, socket_connect_timeout=2, decode_responses=True)

    @property
    def mongo(self) -> AsyncDatabase:
        return self.mongo_client[self.settings.mongo_db]

    async def clickhouse(self) -> ClickHouseClient:
        # The ClickHouse client connects as soon as it's created, so create it on first use.
        async with self._clickhouse_lock:  # parallel first requests would each open a client
            if self._clickhouse is None:
                self._clickhouse = await clickhouse_connect.get_async_client(
                    host=self.settings.clickhouse_host,
                    port=self.settings.clickhouse_port,
                    username=self.settings.clickhouse_user,
                    password=self.settings.clickhouse_password,
                    database=self.settings.clickhouse_db,
                    connect_timeout=2,
                )
        return self._clickhouse

    async def close(self) -> None:
        await self.mongo_client.close()
        await self.redis.aclose()
        if self._clickhouse is not None:
            await self._clickhouse.close()
