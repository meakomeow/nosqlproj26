import secrets

from bson import ObjectId
from redis.asyncio import Redis


class SessionStore:
    """Login sessions in Redis: ``session:{token}`` holds the user id and expires on its own.

    The expiry slides: each authenticated request extends it.
    """

    def __init__(self, redis: Redis, ttl_seconds: int) -> None:
        self.redis = redis
        self.ttl = ttl_seconds

    @staticmethod
    def _key(token: str) -> str:
        return f"session:{token}"

    async def create(self, user_id: ObjectId) -> str:
        token = secrets.token_urlsafe(32)
        await self.redis.set(self._key(token), str(user_id), ex=self.ttl)
        return token

    async def user_id(self, token: str) -> ObjectId | None:
        """The user of a live session, extending its expiry, or None."""
        value = await self.redis.getex(self._key(token), ex=self.ttl)
        return ObjectId(value) if value else None

    async def delete(self, token: str) -> None:
        await self.redis.delete(self._key(token))
