from typing import Any

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from app.domain.catalog import Format, Hall, Row, Seat, SeatType
from app.domain.errors import Conflict
from app.repositories.base import VersionedRepository


class HallRepository(VersionedRepository[Hall]):
    collection_name = "halls"
    entity_name = "hall"

    def to_entity(self, doc: dict[str, Any]) -> Hall:
        return Hall(
            id=doc["_id"],
            cinema_id=doc["cinema_id"],
            name=doc["name"],
            formats=[Format(f) for f in doc["formats"]],
            layout=[
                Row(row=row["row"], seats=[Seat(number=s["number"], type=SeatType(s["type"])) for s in row["seats"]])
                for row in doc["layout"]
            ],
            version=doc["version"],
        )

    def to_document(self, hall: Hall) -> dict[str, Any]:
        return {
            "_id": hall.id,
            "cinema_id": hall.cinema_id,
            "name": hall.name,
            "formats": [f.value for f in hall.formats],
            "layout": [
                {"row": row.row, "seats": [{"number": s.number, "type": s.type.value} for s in row.seats]}
                for row in hall.layout
            ],
            "version": hall.version,
        }

    def duplicate_conflict(self, exc: DuplicateKeyError) -> Conflict:
        return Conflict("This cinema already has a hall with this name", code="hall_name_taken")

    async def list_for_cinema(self, cinema_id: ObjectId) -> list[Hall]:
        return await self.find_many({"cinema_id": cinema_id}, sort=[("name", 1)])
