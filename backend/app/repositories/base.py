from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.asynchronous.database import AsyncDatabase

from app.domain.errors import NotFound


def parse_object_id(value: str, what: str = "document") -> ObjectId:
    """Turn an id from a URL into an ObjectId. A malformed id can't exist, so it's a 404."""
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        raise NotFound(f"{what.capitalize()} not found", code=f"{what}_not_found") from None


class MongoRepository[T]:
    """Base class for repositories: the only code that reads and writes a MongoDB collection.

    Subclasses set ``collection_name`` and convert between documents and domain objects.
    """

    collection_name: str
    entity_name: str = "document"

    def __init__(self, db: AsyncDatabase) -> None:
        self.collection: AsyncCollection = db[self.collection_name]

    def to_entity(self, doc: dict[str, Any]) -> T:
        raise NotImplementedError

    def to_document(self, entity: T) -> dict[str, Any]:
        raise NotImplementedError

    async def find_by_id(self, id_: ObjectId) -> T | None:
        doc = await self.collection.find_one({"_id": id_})
        return self.to_entity(doc) if doc else None

    async def get(self, id_: ObjectId) -> T:
        entity = await self.find_by_id(id_)
        if entity is None:
            raise NotFound(f"{self.entity_name.capitalize()} not found", code=f"{self.entity_name}_not_found")
        return entity
