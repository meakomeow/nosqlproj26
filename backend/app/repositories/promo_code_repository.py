from datetime import datetime
from typing import Any

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.domain.errors import Conflict
from app.domain.order import PromoCode
from app.repositories.base import MongoRepository


class PromoCodeRepository(MongoRepository[PromoCode]):
    collection_name = "promo_codes"
    entity_name = "promo_code"

    def to_entity(self, doc: dict[str, Any]) -> PromoCode:
        return PromoCode(
            id=doc["_id"],
            code=doc["code"],
            discount_percent=doc["discount_percent"],
            valid_from=doc["valid_from"],
            valid_to=doc["valid_to"],
            usage_limit=doc["usage_limit"],
            used=doc["used"],
        )

    def to_document(self, promo: PromoCode) -> dict[str, Any]:
        return {
            "_id": promo.id,
            "code": promo.code,
            "discount_percent": promo.discount_percent,
            "valid_from": promo.valid_from,
            "valid_to": promo.valid_to,
            "usage_limit": promo.usage_limit,
            "used": promo.used,
        }

    def duplicate_conflict(self, exc: DuplicateKeyError) -> Conflict:
        return Conflict("A promo code with this code already exists", code="promo_code_taken")

    async def find_by_code(self, code: str) -> PromoCode | None:
        doc = await self.collection.find_one({"code": code})
        return self.to_entity(doc) if doc else None

    async def list(self) -> list[PromoCode]:
        return await self.find_many({}, sort=[("code", 1)])

    async def reserve_use(self, code: str, now: datetime) -> PromoCode | None:
        """Count one use of a valid code that isn't used up. None if no such code.

        The limit is checked by the update itself, so parallel checkouts can't use a code
        more times than its limit allows.
        """
        doc = await self.collection.find_one_and_update(
            {
                "code": code,
                "valid_from": {"$lte": now},
                "valid_to": {"$gte": now},
                "$expr": {"$lt": ["$used", "$usage_limit"]},
            },
            {"$inc": {"used": 1}},
            return_document=ReturnDocument.AFTER,
        )
        return self.to_entity(doc) if doc else None

    async def give_back_use(self, code: str) -> None:
        """Undo ``reserve_use`` after the order it was reserved for failed."""
        await self.collection.update_one({"code": code, "used": {"$gt": 0}}, {"$inc": {"used": -1}})
