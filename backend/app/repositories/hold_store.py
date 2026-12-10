from bson import ObjectId
from redis.asyncio import Redis

# Take a free seat, or restart the expiry of the user's own hold, in one atomic step.
_TAKE = """
if redis.call('SET', KEYS[1], ARGV[1], 'NX', 'EX', ARGV[2]) then
    return 1
end
if redis.call('GET', KEYS[1]) == ARGV[1] then
    redis.call('EXPIRE', KEYS[1], ARGV[2])
    return 1
end
return 0
"""

# Delete the hold only if it still belongs to this user: a check and a delete in one atomic step,
# so a user can't release a hold that expired and was then taken by someone else.
_RELEASE_IF_OWNER = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


class HoldStore:
    """Seat holds in Redis (FR5): ``hold:{screening}:{seat}`` holds the user id and expires on its own.

    A hold is taken with ``SET NX EX``, so of two users who click the same seat only one gets it.
    Holds only keep the seat map honest while people choose: the unique index on paid orders is
    what stops a seat being sold twice, even if a hold is lost.
    """

    def __init__(self, redis: Redis, ttl_seconds: int) -> None:
        self.redis = redis
        self.ttl = ttl_seconds
        self._take = redis.register_script(_TAKE)
        self._release = redis.register_script(_RELEASE_IF_OWNER)

    @staticmethod
    def key(screening_id: ObjectId, seat: str) -> str:
        return f"hold:{screening_id}:{seat}"

    async def take(self, screening_id: ObjectId, seat: str, user_id: ObjectId) -> bool:
        """Hold the seat for the user. False if someone else holds it.

        Holding a seat the user already holds succeeds and restarts its expiry.
        """
        taken = await self._take(keys=[self.key(screening_id, seat)], args=[str(user_id), self.ttl])
        return bool(taken)

    async def release(self, screening_id: ObjectId, seat: str, user_id: ObjectId) -> bool:
        """Drop the user's hold. False if the seat isn't held by this user."""
        return bool(await self._release(keys=[self.key(screening_id, seat)], args=[str(user_id)]))

    async def holders(self, screening_id: ObjectId, seats: list[str]) -> dict[str, ObjectId]:
        """Who holds each of ``seats``; seats nobody holds are left out. One MGET for all seats."""
        if not seats:
            return {}
        values = await self.redis.mget([self.key(screening_id, seat) for seat in seats])
        return {seat: ObjectId(value) for seat, value in zip(seats, values, strict=True) if value}

    async def ttl_of(self, screening_id: ObjectId, seat: str) -> int:
        """Seconds until the hold expires (negative if there's no hold)."""
        return await self.redis.ttl(self.key(screening_id, seat))

    async def release_all(self, screening_id: ObjectId, seats: list[str], user_id: ObjectId) -> None:
        for seat in seats:
            await self.release(screening_id, seat, user_id)
