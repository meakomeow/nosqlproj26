from datetime import datetime
from typing import Any

from bson import Decimal128, ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.domain.catalog import SeatType
from app.domain.errors import Conflict
from app.domain.order import REFUND_DEADLINE, Order, OrderStatus, Ticket
from app.repositories.base import MongoRepository

PAID = OrderStatus.PAID.value


class OrderRepository(MongoRepository[Order]):
    collection_name = "orders"
    entity_name = "order"

    def to_entity(self, doc: dict[str, Any]) -> Order:
        return Order(
            id=doc["_id"],
            user_id=doc["user_id"],
            screening_id=doc["screening_id"],
            screening_starts_at=doc["screening_starts_at"],
            tickets=[
                Ticket(
                    code=t["code"],
                    seat=t["seat"],
                    seat_type=SeatType(t["seat_type"]),
                    price=t["price"].to_decimal(),
                    scanned_at=t["scanned_at"],
                )
                for t in doc["tickets"]
            ],
            total=doc["total"].to_decimal(),
            status=OrderStatus(doc["status"]),
            created_at=doc["created_at"],
            promo_code=doc.get("promo_code"),
            discount_percent=doc["discount_percent"],
            refunded_at=doc.get("refunded_at"),
        )

    def to_document(self, order: Order) -> dict[str, Any]:
        return {
            "_id": order.id,
            "user_id": order.user_id,
            "screening_id": order.screening_id,
            "screening_starts_at": order.screening_starts_at,
            "tickets": [
                {
                    "code": t.code,
                    "seat": t.seat,
                    "seat_type": t.seat_type.value,
                    "price": Decimal128(t.price),
                    "scanned_at": t.scanned_at,
                }
                for t in order.tickets
            ],
            "total": Decimal128(order.total),
            "discount_percent": order.discount_percent,
            "promo_code": order.promo_code,
            "status": order.status.value,
            "created_at": order.created_at,
            "refunded_at": order.refunded_at,
        }

    def duplicate_conflict(self, exc: DuplicateKeyError) -> Conflict:
        if "tickets.seat" in (exc.details or {}).get("keyPattern", {}):
            return Conflict("Some of these seats are already sold", code="seats_taken")
        return Conflict("This order conflicts with existing data", code="order_conflict")

    async def sold_seats(self, screening_id: ObjectId, among: list[str] | None = None) -> set[str]:
        """Seats of the screening in paid orders (only those in ``among``, if given)."""
        query: dict[str, Any] = {"screening_id": screening_id, "status": PAID}
        if among is not None:
            query["tickets.seat"] = {"$in": among}
        docs = await self.collection.find(query, projection={"tickets.seat": 1}).to_list()
        sold = {t["seat"] for doc in docs for t in doc["tickets"]}
        return sold & set(among) if among is not None else sold

    async def list_for_user(self, user_id: ObjectId) -> list[Order]:
        return await self.find_many({"user_id": user_id}, sort=[("created_at", -1)])

    async def refund(self, order_id: ObjectId, user_id: ObjectId, now: datetime) -> Order | None:
        """Refund the user's paid order if its screening starts more than 2 hours from now.

        The status, the owner and the deadline are all checked in the one update that refunds,
        so neither a second refund nor a refund at the last moment can slip through.
        None if nothing matched.
        """
        doc = await self.collection.find_one_and_update(
            {
                "_id": order_id,
                "user_id": user_id,
                "status": PAID,
                "screening_starts_at": {"$gt": now + REFUND_DEADLINE},
            },
            {"$set": {"status": OrderStatus.REFUNDED.value, "refunded_at": now}},
            return_document=ReturnDocument.AFTER,
        )
        return self.to_entity(doc) if doc else None

    async def refund_screening(self, screening_id: ObjectId, now: datetime) -> list[Order]:
        """Refund every paid order of a cancelled screening, whatever the deadline.

        One conditional update per order rather than one update_many, so the caller learns exactly
        which orders *this call* refunded: a customer's own refund or another caller running at the
        same time gets the others, and each refund is reported once (for analytics events).
        """
        refunded = []
        while doc := await self.collection.find_one_and_update(
            {"screening_id": screening_id, "status": PAID},
            {"$set": {"status": OrderStatus.REFUNDED.value, "refunded_at": now}},
            return_document=ReturnDocument.AFTER,
        ):
            refunded.append(self.to_entity(doc))
        return refunded

    async def find_by_ticket_code(self, code: str) -> Order | None:
        doc = await self.collection.find_one({"tickets.code": code})
        return self.to_entity(doc) if doc else None

    async def scan_ticket(self, code: str, screening_id: ObjectId, now: datetime) -> Order | None:
        """Mark a ticket scanned if it's for this screening, its order is paid, it isn't scanned yet
        and the screening starts within 2 hours.

        Every condition is part of the one update that sets ``scanned_at``, so of two scans of
        the same ticket at the same moment only one matches. The time condition is the exact
        opposite of the refund's, so an order can't be both refunded and scanned, whatever the
        timing. None if nothing matched.
        """
        doc = await self.collection.find_one_and_update(
            {
                "screening_id": screening_id,
                "status": PAID,
                "screening_starts_at": {"$lte": now + REFUND_DEADLINE},
                "tickets": {"$elemMatch": {"code": code, "scanned_at": None}},
            },
            # `$` is the ticket that $elemMatch found.
            {"$set": {"tickets.$.scanned_at": now}},
            return_document=ReturnDocument.AFTER,
        )
        return self.to_entity(doc) if doc else None

    async def has_attended(self, user_id: ObjectId, screening_ids: list[ObjectId]) -> bool:
        """True if the user has a paid order with a scanned ticket for any of the screenings."""
        if not screening_ids:
            return False
        return await self.exists(
            {
                "user_id": user_id,
                "screening_id": {"$in": screening_ids},
                "status": PAID,
                "tickets.scanned_at": {"$ne": None},
            }
        )
