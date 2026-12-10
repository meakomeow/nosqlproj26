"""MongoDB collections: their $jsonSchema validators and indexes.

This file is the single source of truth for the database shape. ``init_db`` applies it on
every startup, so a teammate who pulls a change gets the same validators and indexes.

The unique indexes are where conflicting writes are stopped (see "Conflicting data" in
docs/requirements.md): MongoDB itself rejects the second of two conflicting writes.
"""

from dataclasses import dataclass, field
from typing import Any

from pymongo import ASCENDING, DESCENDING, IndexModel

SEAT_ID_PATTERN = "^[A-Z]{1,2}-[0-9]{1,3}$"  # row letter(s), dash, seat number: "E-7"
SEAT_TYPES = ["standard", "vip", "wheelchair"]
FORMATS = ["2D", "3D", "IMAX"]
ROLES = ["customer", "staff", "admin"]
AGE_RATINGS = ["V", "N-7", "N-13", "N-16", "N-18"]

OBJECT_ID = {"bsonType": "objectId"}
DATE = {"bsonType": "date"}
DATE_OR_NULL = {"bsonType": ["date", "null"]}
MONEY = {"bsonType": "decimal", "minimum": 0}
VERSION = {"bsonType": "int", "minimum": 1}


def text(min_length: int = 1, max_length: int = 200, **extra: Any) -> dict:
    return {"bsonType": "string", "minLength": min_length, "maxLength": max_length, **extra}


def obj(required: list[str], properties: dict, *, closed: bool = True) -> dict:
    """An object schema. ``closed`` rejects fields that aren't listed."""
    schema = {"bsonType": "object", "required": required, "properties": properties}
    if closed:
        schema["additionalProperties"] = False
    return schema


def document(required: list[str], properties: dict) -> dict:
    """A top-level document: like ``obj`` but always allows ``_id``."""
    return {"$jsonSchema": obj(required, {"_id": OBJECT_ID, **properties})}


@dataclass(frozen=True)
class CollectionSpec:
    name: str
    validator: dict
    indexes: list[IndexModel] = field(default_factory=list)


USERS = CollectionSpec(
    name="users",
    validator=document(
        ["name", "surname", "birth_year", "email", "password_hash", "role", "created_at", "watchlist"],
        {
            "name": text(max_length=100),
            "surname": text(max_length=100),
            "birth_year": {"bsonType": "int", "minimum": 1900, "maximum": 2100},
            # Emails are stored in lower case, so a plain unique index is case-insensitive.
            "email": text(min_length=3, max_length=254, pattern="^[^@\\sA-Z]+@[^@\\sA-Z]+$"),
            "password_hash": text(max_length=500),
            "role": {"enum": ROLES},
            "created_at": DATE,
            "watchlist": {"bsonType": "array", "uniqueItems": True, "items": OBJECT_ID},
        },
    ),
    indexes=[IndexModel([("email", ASCENDING)], name="email_unique", unique=True)],
)

CINEMAS = CollectionSpec(
    name="cinemas",
    validator=document(
        ["name", "city", "address", "opening_hours", "version"],
        {
            "name": text(),
            "city": text(max_length=100),
            "address": text(),
            "opening_hours": obj(
                ["open", "close"],
                {"open": text(pattern="^[0-2][0-9]:[0-5][0-9]$"), "close": text(pattern="^[0-2][0-9]:[0-5][0-9]$")},
            ),
            "version": VERSION,
        },
    ),
    indexes=[IndexModel([("city", ASCENDING), ("name", ASCENDING)], name="city_name_unique", unique=True)],
)

HALLS = CollectionSpec(
    name="halls",
    validator=document(
        ["cinema_id", "name", "formats", "layout", "version"],
        {
            "cinema_id": OBJECT_ID,
            "name": text(max_length=100),
            "formats": {"bsonType": "array", "minItems": 1, "uniqueItems": True, "items": {"enum": FORMATS}},
            "layout": {
                "bsonType": "array",
                "minItems": 1,
                "items": obj(
                    ["row", "seats"],
                    {
                        "row": text(max_length=2, pattern="^[A-Z]{1,2}$"),
                        "seats": {
                            "bsonType": "array",
                            "minItems": 1,
                            "items": obj(
                                ["number", "type"],
                                {"number": {"bsonType": "int", "minimum": 1, "maximum": 999}, "type": {"enum": SEAT_TYPES}},
                            ),
                        },
                    },
                ),
            },
            "version": VERSION,
            # Bumped by every new screening, so a layout change can tell that one was just added.
            "screenings_added": {"bsonType": "int", "minimum": 0},
        },
    ),
    indexes=[IndexModel([("cinema_id", ASCENDING), ("name", ASCENDING)], name="cinema_hall_name_unique", unique=True)],
)

MOVIES = CollectionSpec(
    name="movies",
    validator=document(
        ["title", "description", "genres", "duration_min", "age_rating", "release_date", "languages", "cast", "directors", "version"],
        {
            "title": text(),
            "description": text(max_length=5000),
            "genres": {"bsonType": "array", "uniqueItems": True, "items": text(max_length=50)},
            "duration_min": {"bsonType": "int", "minimum": 1, "maximum": 600},
            "age_rating": {"enum": AGE_RATINGS},
            "release_date": DATE,
            "languages": {"bsonType": "array", "items": text(max_length=50)},
            "poster_url": {"bsonType": ["string", "null"], "maxLength": 1000},
            "cast": {
                "bsonType": "array",
                "items": obj(["name", "character"], {"name": text(), "character": text()}),
            },
            "directors": {"bsonType": "array", "items": text()},
            "version": VERSION,
        },
    ),
    indexes=[
        IndexModel([("release_date", DESCENDING)], name="release_date"),
        IndexModel([("genres", ASCENDING)], name="genres"),
    ],
)

SCREENINGS = CollectionSpec(
    name="screenings",
    validator=document(
        ["movie_id", "hall_id", "cinema_id", "starts_at", "ends_at", "format", "language", "prices", "status", "slots", "version"],
        {
            "movie_id": OBJECT_ID,
            "hall_id": OBJECT_ID,
            "cinema_id": OBJECT_ID,
            "starts_at": DATE,
            "ends_at": DATE,
            "format": {"enum": FORMATS},
            "language": text(max_length=50),
            "subtitles": {"bsonType": ["string", "null"], "maxLength": 50},
            "prices": obj(SEAT_TYPES, {seat_type: MONEY for seat_type in SEAT_TYPES}),
            "status": {"enum": ["scheduled", "cancelled"]},
            # Starts of the 15-minute slots the screening occupies, including cleaning.
            "slots": {"bsonType": "array", "minItems": 1, "items": DATE},
            "version": VERSION,
        },
    ),
    indexes=[
        # FR3: two scheduled screenings can't share a 15-minute slot of the same hall.
        IndexModel(
            [("hall_id", ASCENDING), ("slots", ASCENDING)],
            name="hall_slot_unique",
            unique=True,
            partialFilterExpression={"status": "scheduled"},
        ),
        IndexModel([("cinema_id", ASCENDING), ("starts_at", ASCENDING)], name="cinema_schedule"),
        IndexModel([("movie_id", ASCENDING), ("starts_at", ASCENDING)], name="movie_schedule"),
    ],
)

TICKET = obj(
    ["code", "seat", "seat_type", "price", "scanned_at"],
    {
        "code": text(min_length=8, max_length=64),
        "seat": text(pattern=SEAT_ID_PATTERN),
        "seat_type": {"enum": SEAT_TYPES},
        "price": MONEY,
        "scanned_at": DATE_OR_NULL,
    },
)

ORDERS = CollectionSpec(
    name="orders",
    validator=document(
        ["user_id", "screening_id", "screening_starts_at", "tickets", "total", "discount_percent", "status", "created_at"],
        {
            "user_id": OBJECT_ID,
            "screening_id": OBJECT_ID,
            # Copied from the screening, so a refund checks its deadline in one conditional update.
            "screening_starts_at": DATE,
            "tickets": {"bsonType": "array", "minItems": 1, "maxItems": 8, "items": TICKET},
            "promo_code": {"bsonType": ["string", "null"], "pattern": "^[A-Z0-9]{3,20}$"},
            "discount_percent": {"bsonType": "int", "minimum": 0, "maximum": 100},
            "total": MONEY,
            "status": {"enum": ["paid", "refunded"]},
            "created_at": DATE,
            "refunded_at": DATE_OR_NULL,
        },
    ),
    indexes=[
        # FR5: a seat of a screening can be in only one paid order.
        IndexModel(
            [("screening_id", ASCENDING), ("tickets.seat", ASCENDING)],
            name="screening_seat_unique",
            unique=True,
            partialFilterExpression={"status": "paid"},
        ),
        IndexModel([("tickets.code", ASCENDING)], name="ticket_code_unique", unique=True),
        IndexModel([("user_id", ASCENDING), ("created_at", DESCENDING)], name="user_orders"),
    ],
)

PROMO_CODES = CollectionSpec(
    name="promo_codes",
    validator=document(
        ["code", "discount_percent", "valid_from", "valid_to", "usage_limit", "used"],
        {
            "code": text(min_length=3, max_length=20, pattern="^[A-Z0-9]+$"),
            "discount_percent": {"bsonType": "int", "minimum": 1, "maximum": 100},
            "valid_from": DATE,
            "valid_to": DATE,
            "usage_limit": {"bsonType": "int", "minimum": 1},
            "used": {"bsonType": "int", "minimum": 0},
        },
    ),
    indexes=[IndexModel([("code", ASCENDING)], name="code_unique", unique=True)],
)

REVIEWS = CollectionSpec(
    name="reviews",
    validator=document(
        ["user_id", "movie_id", "rating", "text", "created_at"],
        {
            "user_id": OBJECT_ID,
            "movie_id": OBJECT_ID,
            "rating": {"bsonType": "int", "minimum": 1, "maximum": 10},
            "text": text(min_length=0, max_length=2000),
            "created_at": DATE,
        },
    ),
    indexes=[
        # FR9: one review per user and movie.
        IndexModel([("user_id", ASCENDING), ("movie_id", ASCENDING)], name="user_movie_unique", unique=True),
        IndexModel([("movie_id", ASCENDING), ("created_at", DESCENDING), ("_id", DESCENDING)], name="movie_reviews_page"),
    ],
)

ALL_COLLECTIONS = [USERS, CINEMAS, HALLS, MOVIES, SCREENINGS, ORDERS, PROMO_CODES, REVIEWS]
