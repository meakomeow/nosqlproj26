from abc import ABC, abstractmethod
from typing import Any, Protocol

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import ReturnDocument
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from app.domain.errors import Conflict, NotFound


def parse_object_id(value: str, what: str = "document") -> ObjectId:
    """Turn an id from a URL into an ObjectId. A malformed id can't exist, so it's a 404."""
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        raise NotFound(f"{what.capitalize()} not found", code=f"{what}_not_found") from None


class Entity(Protocol):
    id: ObjectId


class Versioned(Protocol):
    id: ObjectId
    version: int


class MongoRepository[T: Entity](ABC):
    """Base class for repositories: the only code that reads and writes a MongoDB collection.

    Subclasses set ``collection_name`` and convert between documents and domain objects; the
    shared reads and writes below work for every collection through those two methods.
    """

    collection_name: str
    entity_name: str = "document"

    def __init__(self, db: AsyncDatabase) -> None:
        self.collection: AsyncCollection = db[self.collection_name]

    @abstractmethod
    def to_entity(self, doc: dict[str, Any]) -> T: ...

    @abstractmethod
    def to_document(self, entity: T) -> dict[str, Any]: ...

    def duplicate_conflict(self, exc: DuplicateKeyError) -> Conflict:
        """The error for a write that broke one of the collection's unique indexes."""
        return Conflict(f"This {self.entity_name} conflicts with existing data", code=f"{self.entity_name}_conflict")

    def not_found(self) -> NotFound:
        return NotFound(f"{self.entity_name.capitalize()} not found", code=f"{self.entity_name}_not_found")

    async def find_by_id(self, id_: ObjectId) -> T | None:
        doc = await self.collection.find_one({"_id": id_})
        return self.to_entity(doc) if doc else None

    async def get(self, id_: ObjectId) -> T:
        entity = await self.find_by_id(id_)
        if entity is None:
            raise self.not_found()
        return entity

    async def find_many(
        self, query: dict[str, Any], sort: list[tuple[str, int]] | None = None, limit: int = 0
    ) -> list[T]:
        docs = await self.collection.find(query, sort=sort, limit=limit).to_list()
        return [self.to_entity(doc) for doc in docs]

    async def find_by_ids(self, ids: set[ObjectId]) -> dict[ObjectId, T]:
        docs = await self.collection.find({"_id": {"$in": list(ids)}}).to_list()
        return {doc["_id"]: self.to_entity(doc) for doc in docs}

    async def exists(self, query: dict[str, Any]) -> bool:
        return await self.collection.find_one(query, projection={"_id": 1}) is not None

    async def insert(self, entity: T) -> None:
        # No "check, then insert": unique indexes decide, so two parallel requests
        # can't both create the same thing.
        try:
            await self.collection.insert_one(self.to_document(entity))
        except DuplicateKeyError as exc:
            raise self.duplicate_conflict(exc) from None

    async def delete(self, id_: ObjectId) -> None:
        result = await self.collection.delete_one({"_id": id_})
        if result.deleted_count == 0:
            raise self.not_found()


class VersionedRepository[T: Versioned](MongoRepository[T]):
    """A repository whose documents carry a ``version`` for optimistic locking.

    An update names the version the client read. It only matches while the stored document
    still has that version, and increments it, so of two admins editing the same document
    the second one gets 409 instead of silently overwriting the first one's change.
    """

    async def update(self, entity: T, read_version: int, also_match: dict[str, Any] | None = None) -> T:
        """Save ``entity`` if it's still at ``read_version`` (and matches ``also_match``), else 409."""
        changes = self.to_document(entity)
        del changes["_id"], changes["version"]
        try:
            doc = await self.collection.find_one_and_update(
                {"_id": entity.id, "version": read_version, **(also_match or {})},
                {"$set": changes, "$inc": {"version": 1}},
                return_document=ReturnDocument.AFTER,
            )
        except DuplicateKeyError as exc:
            raise self.duplicate_conflict(exc) from None
        if doc is None:
            current = await self.get(entity.id)  # 404 if it's gone
            raise Conflict(
                f"Someone else changed this {self.entity_name}; reload it and try again",
                code="version_conflict",
                details={"your_version": read_version, "current_version": current.version},
            )
        return self.to_entity(doc)
