from typing import Any

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from app.domain.errors import Conflict
from app.domain.review import Rating, Review
from app.repositories.base import MongoRepository


class ReviewRepository(MongoRepository[Review]):
    collection_name = "reviews"
    entity_name = "review"

    def to_entity(self, doc: dict[str, Any]) -> Review:
        return Review(
            id=doc["_id"],
            user_id=doc["user_id"],
            movie_id=doc["movie_id"],
            rating=doc["rating"],
            text=doc["text"],
            created_at=doc["created_at"],
        )

    def to_document(self, review: Review) -> dict[str, Any]:
        return {
            "_id": review.id,
            "user_id": review.user_id,
            "movie_id": review.movie_id,
            "rating": review.rating,
            "text": review.text,
            "created_at": review.created_at,
        }

    def duplicate_conflict(self, exc: DuplicateKeyError) -> Conflict:
        # The unique index {user_id, movie_id}: one review per user and movie, even for parallel posts.
        return Conflict("You have already reviewed this movie", code="already_reviewed")

    async def list_for_movie(self, movie_id: ObjectId, limit: int, after: Review | None = None) -> list[Review]:
        """Newest first, one page at a time: `after` is the last review of the previous page.

        Sorted by (created_at, _id) so reviews with the same timestamp still have a fixed order
        and none is skipped or repeated between pages.
        """
        query: dict[str, Any] = {"movie_id": movie_id}
        if after is not None:
            query["$or"] = [
                {"created_at": {"$lt": after.created_at}},
                {"created_at": after.created_at, "_id": {"$lt": after.id}},
            ]
        return await self.find_many(query, sort=[("created_at", -1), ("_id", -1)], limit=limit)

    async def list_for_user(self, user_id: ObjectId) -> list[Review]:
        return await self.find_many({"user_id": user_id}, sort=[("created_at", -1)])

    async def rating(self, movie_id: ObjectId) -> Rating:
        cursor = await self.collection.aggregate(
            [
                {"$match": {"movie_id": movie_id}},
                {"$group": {"_id": None, "average": {"$avg": "$rating"}, "count": {"$sum": 1}}},
            ]
        )
        result = await cursor.to_list()
        if not result:
            return Rating(average=None, count=0)
        return Rating(average=round(result[0]["average"], 2), count=result[0]["count"])
