from typing import Any

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from app.domain.errors import Conflict
from app.domain.user import Role, User
from app.repositories.base import MongoRepository


class UserRepository(MongoRepository[User]):
    collection_name = "users"
    entity_name = "user"

    def to_entity(self, doc: dict[str, Any]) -> User:
        return User(
            id=doc["_id"],
            name=doc["name"],
            surname=doc["surname"],
            birth_year=doc["birth_year"],
            email=doc["email"],
            password_hash=doc["password_hash"],
            role=Role(doc["role"]),
            created_at=doc["created_at"],
            watchlist=doc.get("watchlist", []),
        )

    def to_document(self, user: User) -> dict[str, Any]:
        return {
            "_id": user.id,
            "name": user.name,
            "surname": user.surname,
            "birth_year": user.birth_year,
            "email": user.email,
            "password_hash": user.password_hash,
            "role": user.role.value,
            "created_at": user.created_at,
            "watchlist": user.watchlist,
        }

    async def add(self, user: User) -> None:
        # No "check, then insert": the unique index decides, so two parallel
        # registrations with one email can't both succeed.
        try:
            await self.collection.insert_one(self.to_document(user))
        except DuplicateKeyError:
            raise Conflict("Email is already registered", code="email_taken") from None

    async def find_by_email(self, email: str) -> User | None:
        doc = await self.collection.find_one({"email": email})
        return self.to_entity(doc) if doc else None

    async def add_to_watchlist(self, user_id: ObjectId, movie_id: ObjectId) -> None:
        # $addToSet: adding a movie twice, even in parallel, leaves one copy (FR10).
        await self.collection.update_one({"_id": user_id}, {"$addToSet": {"watchlist": movie_id}})

    async def remove_from_watchlist(self, user_id: ObjectId, movie_id: ObjectId) -> None:
        await self.collection.update_one({"_id": user_id}, {"$pull": {"watchlist": movie_id}})

    async def set_role(self, user_id: ObjectId, role: Role) -> bool:
        result = await self.collection.update_one({"_id": user_id}, {"$set": {"role": role.value}})
        return result.matched_count == 1
