import json
from collections.abc import Awaitable, Callable
from typing import Any

from redis.asyncio import Redis


class ResponseCache:
    """Cached API responses (schedule, movie pages) in Redis, as JSON.

    Keys look like ``cache:{generation}:{name}``. ``clear`` increments the generation, so every
    older key is never read again and expires on its own. That's one Redis command however many
    responses are cached, and it avoids the race of deleting keys: a request that read the data
    just before a change may still store its now outdated result, but under the old generation,
    where nobody looks.
    """

    GENERATION_KEY = "cache:generation"

    def __init__(self, redis: Redis, ttl_seconds: int) -> None:
        self.redis = redis
        self.ttl = ttl_seconds

    async def get_or_build(self, name: str, build: Callable[[], Awaitable[Any]]) -> tuple[Any, bool]:
        """The cached value of ``name``, or the result of ``build`` (then cached).

        Returns the value and whether it came from the cache. ``build`` must return
        something ``json.dumps`` can store.
        """
        generation = await self.redis.get(self.GENERATION_KEY) or "0"
        key = f"cache:{generation}:{name}"
        cached = await self.redis.get(key)
        if cached is not None:
            return json.loads(cached), True
        value = await build()
        await self.redis.set(key, json.dumps(value), ex=self.ttl)
        return value, False

    async def clear(self) -> None:
        """Forget every cached response. Call it after the change is saved, not before."""
        await self.redis.incr(self.GENERATION_KEY)
