from datetime import datetime
from typing import Any

from bson import Decimal128, ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.domain.catalog import Format, SeatType
from app.domain.errors import Conflict
from app.domain.screening import Screening, ScreeningStatus
from app.repositories.base import VersionedRepository


class ScreeningRepository(VersionedRepository[Screening]):
    collection_name = "screenings"
    entity_name = "screening"

    def to_entity(self, doc: dict[str, Any]) -> Screening:
        return Screening(
            id=doc["_id"],
            movie_id=doc["movie_id"],
            hall_id=doc["hall_id"],
            cinema_id=doc["cinema_id"],
            starts_at=doc["starts_at"],
            ends_at=doc["ends_at"],
            format=Format(doc["format"]),
            language=doc["language"],
            subtitles=doc.get("subtitles"),
            prices={SeatType(k): v.to_decimal() for k, v in doc["prices"].items()},
            status=ScreeningStatus(doc["status"]),
            slots=doc["slots"],
            version=doc["version"],
        )

    def to_document(self, screening: Screening) -> dict[str, Any]:
        return {
            "_id": screening.id,
            "movie_id": screening.movie_id,
            "hall_id": screening.hall_id,
            "cinema_id": screening.cinema_id,
            "starts_at": screening.starts_at,
            "ends_at": screening.ends_at,
            "format": screening.format.value,
            "language": screening.language,
            "subtitles": screening.subtitles,
            "prices": {k.value: Decimal128(v) for k, v in screening.prices.items()},
            "status": screening.status.value,
            "slots": screening.slots,
            "version": screening.version,
        }

    def duplicate_conflict(self, exc: DuplicateKeyError) -> Conflict:
        # The only unique index is hall_slot_unique: another scheduled screening holds a slot.
        return Conflict("The hall is busy at this time", code="hall_busy")

    async def ids_for_movie(self, movie_id: ObjectId) -> list[ObjectId]:
        """Ids of every screening of the movie, cancelled ones included."""
        docs = await self.collection.find({"movie_id": movie_id}, projection={"_id": 1}).to_list()
        return [doc["_id"] for doc in docs]

    async def find_overlapping(self, hall_id: ObjectId, slots: list[datetime]) -> list[Screening]:
        """Scheduled screenings of the hall that occupy any of ``slots``."""
        return await self.find_many(
            {"hall_id": hall_id, "status": ScreeningStatus.SCHEDULED.value, "slots": {"$in": slots}},
            sort=[("starts_at", 1)],
        )

    async def find_scheduled(
        self,
        *,
        starts_from: datetime,
        starts_before: datetime,
        cinema_id: ObjectId | None = None,
        movie_id: ObjectId | None = None,
    ) -> list[Screening]:
        query: dict[str, Any] = {
            "status": ScreeningStatus.SCHEDULED.value,
            "starts_at": {"$gte": starts_from, "$lt": starts_before},
        }
        if cinema_id is not None:
            query["cinema_id"] = cinema_id
        if movie_id is not None:
            query["movie_id"] = movie_id
        return await self.find_many(query, sort=[("starts_at", 1)])

    async def cancel(self, screening_id: ObjectId, now: datetime) -> Screening:
        """Cancel a scheduled screening that hasn't started.

        One conditional update, so a cancel can't race another cancel. Cancelling takes the
        screening out of the partial unique index, which frees its slots for a new screening.
        """
        doc = await self.collection.find_one_and_update(
            {"_id": screening_id, "status": ScreeningStatus.SCHEDULED.value, "starts_at": {"$gt": now}},
            {"$set": {"status": ScreeningStatus.CANCELLED.value}, "$inc": {"version": 1}},
            return_document=ReturnDocument.AFTER,
        )
        if doc is not None:
            return self.to_entity(doc)
        current = await self.get(screening_id)  # 404 if it doesn't exist
        if current.status is ScreeningStatus.CANCELLED:
            raise Conflict("The screening is already cancelled", code="already_cancelled")
        raise Conflict("The screening has already started", code="screening_started")
