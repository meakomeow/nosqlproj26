import json
from collections.abc import Awaitable, Callable
from typing import Any

from redis.asyncio import Redis

# Schedules and movie pages: cleared by any change to cinemas, halls, movies or screenings.
CATALOG = "catalog"
# Analytics reports: never cleared, they just expire (see REPORT_CACHE_TTL_SECONDS).
REPORTS = "reports"


def rating_scope(movie_id: object) -> str:
    """The scope of one movie's average rating: cleared by a new review of that movie only."""
    return f"rating:{movie_id}"


class ResponseCache:
    """Cached API responses in Redis, as JSON, grouped into scopes that are cleared together.

    Keys look like ``cache:{scope}:{generation}:{name}``. ``clear(scope)`` increments the scope's
    generation, so every older key of the scope is never read again and expires on its own.
    That's one Redis command however many responses are cached, and it avoids the race of
    deleting keys: a request that read the data just before a change may still store its now
    outdated result, but under the old generation, where nobody looks.
    """

    def __init__(self, redis: Redis, ttl_seconds: int, scope_ttls: dict[str, int] | None = None) -> None:
        self.redis = redis
        self.ttl = ttl_seconds
        self.scope_ttls = scope_ttls or {}

    @staticmethod
    def _generation_key(scope: str) -> str:
        return f"cache:{scope}:generation"

    async def get_or_build(
        self, name: str, build: Callable[[], Awaitable[Any]], scope: str = CATALOG
    ) -> tuple[Any, bool]:
        """The cached value of ``name``, or the result of ``build`` (then cached).

        Returns the value and whether it came from the cache. ``build`` must return
        something ``json.dumps`` can store.
        """
        generation = await self.redis.get(self._generation_key(scope)) or "0"
        key = f"cache:{scope}:{generation}:{name}"
        cached = await self.redis.get(key)
        if cached is not None:
            return json.loads(cached), True
        value = await build()
        await self.redis.set(key, json.dumps(value), ex=self.scope_ttls.get(scope, self.ttl))
        return value, False

    async def clear(self, scope: str = CATALOG) -> None:
        """Forget every cached response of ``scope``. Call it after the change is saved, not before."""
        await self.redis.incr(self._generation_key(scope))
