"""Step 1: the database itself rejects invalid documents and conflicting writes.

These tests write straight to MongoDB, bypassing the API, to show that the rules hold
even if application code has a bug.
"""

from datetime import UTC, datetime, timedelta

import pytest
from bson import Decimal128, ObjectId
from pymongo.errors import DuplicateKeyError, WriteError

NOW = datetime(2026, 12, 12, 18, 0, tzinfo=UTC)


def user_doc(**overrides) -> dict:
    doc = {
        "name": "Ona",
        "surname": "Onaite",
        "birth_year": 1998,
        "email": "ona@example.com",
        "password_hash": "x",
        "role": "customer",
        "created_at": NOW,
        "watchlist": [],
    }
    return doc | overrides


def ticket(seat: str, code: str | None = None) -> dict:
    return {
        "code": code or ObjectId().binary.hex(),
        "seat": seat,
        "seat_type": "standard",
        "price": Decimal128("9.50"),
        "scanned_at": None,
    }


def order_doc(screening_id: ObjectId, seats: list[str], status: str = "paid") -> dict:
    return {
        "user_id": ObjectId(),
        "screening_id": screening_id,
        "screening_starts_at": NOW + timedelta(days=1),
        "tickets": [ticket(s) for s in seats],
        "promo_code": None,
        "total": Decimal128("19.00"),
        "discount_percent": 0,
        "status": status,
        "created_at": NOW,
    }


def screening_doc(hall_id: ObjectId, start: datetime, minutes: int, status: str = "scheduled") -> dict:
    slots = [start + timedelta(minutes=m) for m in range(0, minutes, 15)]
    price = Decimal128("9.50")
    return {
        "movie_id": ObjectId(),
        "hall_id": hall_id,
        "cinema_id": ObjectId(),
        "starts_at": start,
        "ends_at": start + timedelta(minutes=minutes),
        "format": "2D",
        "language": "en",
        "subtitles": "lt",
        "prices": {"standard": price, "vip": price, "wheelchair": price},
        "status": status,
        "slots": slots,
        "version": 1,
    }


@pytest.mark.parametrize(
    "bad",
    [
        {"role": "superuser"},  # unknown role
        {"birth_year": "1998"},  # wrong type
        {"email": "Ona@Example.com"},  # emails must be stored in lower case
        {"extra_field": 1},  # fields that aren't in the schema
    ],
)
def test_validator_rejects_invalid_user(client, mongo_db, bad):
    with pytest.raises(WriteError) as exc:
        mongo_db.users.insert_one(user_doc(**bad))
    assert exc.value.code == 121  # DocumentValidationFailure


def test_validator_rejects_missing_field(client, mongo_db):
    doc = user_doc()
    del doc["surname"]
    with pytest.raises(WriteError):
        mongo_db.users.insert_one(doc)


def test_validator_rejects_bad_seat_id_and_too_many_tickets(client, mongo_db):
    with pytest.raises(WriteError):
        mongo_db.orders.insert_one(order_doc(ObjectId(), ["seven"]))
    with pytest.raises(WriteError):
        mongo_db.orders.insert_one(order_doc(ObjectId(), [f"A-{n}" for n in range(1, 10)]))


def test_email_is_unique(client, mongo_db):
    mongo_db.users.insert_one(user_doc())
    with pytest.raises(DuplicateKeyError):
        mongo_db.users.insert_one(user_doc())


def test_seat_cannot_be_in_two_paid_orders(client, mongo_db):
    screening = ObjectId()
    mongo_db.orders.insert_one(order_doc(screening, ["E-7", "E-8"]))

    # One taken seat makes the whole order fail: the order is one document, so it's all or nothing.
    with pytest.raises(DuplicateKeyError):
        mongo_db.orders.insert_one(order_doc(screening, ["E-8", "E-9"]))
    assert mongo_db.orders.count_documents({"tickets.seat": "E-9"}) == 0

    # The same seat in another screening is fine.
    mongo_db.orders.insert_one(order_doc(ObjectId(), ["E-8"]))


def test_refunded_order_frees_its_seats(client, mongo_db):
    screening = ObjectId()
    first = mongo_db.orders.insert_one(order_doc(screening, ["E-7"])).inserted_id
    mongo_db.orders.update_one({"_id": first}, {"$set": {"status": "refunded", "refunded_at": NOW}})

    mongo_db.orders.insert_one(order_doc(screening, ["E-7"]))
    assert mongo_db.orders.count_documents({"screening_id": screening, "tickets.seat": "E-7"}) == 2


def test_ticket_codes_are_unique(client, mongo_db):
    doc = order_doc(ObjectId(), ["A-1"])
    doc["tickets"][0]["code"] = "SAMECODE1"
    mongo_db.orders.insert_one(doc)
    other = order_doc(ObjectId(), ["A-1"])
    other["tickets"][0]["code"] = "SAMECODE1"
    with pytest.raises(DuplicateKeyError):
        mongo_db.orders.insert_one(other)


def test_screenings_cannot_overlap_in_one_hall(client, mongo_db):
    hall = ObjectId()
    mongo_db.screenings.insert_one(screening_doc(hall, NOW, 150))  # 18:00–20:30

    with pytest.raises(DuplicateKeyError):
        mongo_db.screenings.insert_one(screening_doc(hall, NOW + timedelta(minutes=120), 120))  # 20:00

    mongo_db.screenings.insert_one(screening_doc(hall, NOW + timedelta(minutes=150), 120))  # 20:30: right after
    mongo_db.screenings.insert_one(screening_doc(ObjectId(), NOW, 120))  # another hall


def test_cancelled_screening_frees_its_slots(client, mongo_db):
    hall = ObjectId()
    first = mongo_db.screenings.insert_one(screening_doc(hall, NOW, 150)).inserted_id
    mongo_db.screenings.update_one({"_id": first}, {"$set": {"status": "cancelled"}})
    mongo_db.screenings.insert_one(screening_doc(hall, NOW, 150))


def test_one_review_per_user_and_movie(client, mongo_db):
    review = {"user_id": ObjectId(), "movie_id": ObjectId(), "rating": 8, "text": "Great", "created_at": NOW}
    mongo_db.reviews.insert_one(dict(review))
    with pytest.raises(DuplicateKeyError):
        mongo_db.reviews.insert_one(dict(review))
