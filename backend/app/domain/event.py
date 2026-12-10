"""Analytics events (FR12).

Each event is one wide, flat row in ClickHouse that already carries what reports group by
(movie genres, cinema, hall size, the user's birth year), so reports never join anything.
Ids are stored as strings; reports look names up in MongoDB when they show them.
"""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum


class EventType(StrEnum):
    REGISTRATION = "registration"
    LOGIN = "login"
    MOVIE_VIEW = "movie_view"
    SCHEDULE_VIEW = "schedule_view"
    SEAT_HOLD = "seat_hold"
    PURCHASE = "purchase"
    REFUND = "refund"
    TICKET_SCAN = "ticket_scan"
    # Not user actions, but occupancy needs every screening, including ones that sold nothing.
    SCREENING_SCHEDULED = "screening_scheduled"
    SCREENING_CANCELLED = "screening_cancelled"


@dataclass
class Event:
    type: EventType
    time: datetime
    user_id: str = ""  # empty for anonymous visitors
    user_birth_year: int = 0  # 0 if unknown
    movie_id: str = ""
    genres: list[str] = field(default_factory=list)
    cinema_id: str = ""
    hall_id: str = ""
    hall_capacity: int = 0
    screening_id: str = ""
    screening_starts_at: datetime | None = None
    order_id: str = ""
    tickets: int = 0
    seat_types: list[str] = field(default_factory=list)  # one entry per ticket
    amount: Decimal = Decimal("0")
