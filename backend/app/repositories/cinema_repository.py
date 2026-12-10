from typing import Any

from pymongo.errors import DuplicateKeyError

from app.domain.catalog import Cinema, OpeningHours
from app.domain.errors import Conflict
from app.repositories.base import VersionedRepository


class CinemaRepository(VersionedRepository[Cinema]):
    collection_name = "cinemas"
    entity_name = "cinema"

    def to_entity(self, doc: dict[str, Any]) -> Cinema:
        return Cinema(
            id=doc["_id"],
            name=doc["name"],
            city=doc["city"],
            address=doc["address"],
            opening_hours=OpeningHours(**doc["opening_hours"]),
            version=doc["version"],
        )

    def to_document(self, cinema: Cinema) -> dict[str, Any]:
        return {
            "_id": cinema.id,
            "name": cinema.name,
            "city": cinema.city,
            "address": cinema.address,
            "opening_hours": {"open": cinema.opening_hours.open, "close": cinema.opening_hours.close},
            "version": cinema.version,
        }

    def duplicate_conflict(self, exc: DuplicateKeyError) -> Conflict:
        return Conflict("A cinema with this name already exists in this city", code="cinema_name_taken")

    async def list(self, city: str | None = None) -> list[Cinema]:
        query = {"city": city} if city else {}
        return await self.find_many(query, sort=[("city", 1), ("name", 1)])
