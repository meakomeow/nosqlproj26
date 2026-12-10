"""Cinemas, halls and movies (FR2, FR3)."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum

from bson import ObjectId

from app.domain.errors import ValidationFailed


class SeatType(StrEnum):
    STANDARD = "standard"
    VIP = "vip"
    WHEELCHAIR = "wheelchair"


class Format(StrEnum):
    TWO_D = "2D"
    THREE_D = "3D"
    IMAX = "IMAX"


class AgeRating(StrEnum):
    V = "V"
    N7 = "N-7"
    N13 = "N-13"
    N16 = "N-16"
    N18 = "N-18"


@dataclass
class OpeningHours:
    open: str  # "HH:MM", local time
    close: str  # may be earlier than open: the cinema closes after midnight


@dataclass
class Cinema:
    id: ObjectId
    name: str
    city: str
    address: str
    opening_hours: OpeningHours
    version: int = 1


@dataclass(frozen=True)
class Seat:
    number: int
    type: SeatType


@dataclass
class Row:
    row: str  # "A", "B", ..., "AA"
    seats: list[Seat]


def seat_id(row: str, number: int) -> str:
    """The id a ticket uses for a seat: row, dash, number, for example "E-7"."""
    return f"{row}-{number}"


@dataclass
class Hall:
    id: ObjectId
    cinema_id: ObjectId
    name: str
    formats: list[Format]
    layout: list[Row]
    version: int = 1
    # How many screenings were ever added to the hall; see HallRepository.note_screening_added.
    screenings_added: int = 0

    def seats(self) -> dict[str, SeatType]:
        """Every seat of the hall by its id."""
        return {seat_id(row.row, seat.number): seat.type for row in self.layout for seat in row.seats}

    @property
    def seat_count(self) -> int:
        return sum(len(row.seats) for row in self.layout)

    def ensure_seats_exist(self, seats: list[str]) -> None:
        """422 if any of ``seats`` isn't a seat of this hall."""
        unknown = [seat for seat in seats if seat not in self.seats()]
        if unknown:
            raise ValidationFailed("The hall has no such seats", code="unknown_seats", details={"seats": unknown})

    def validate_layout(self) -> None:
        """Each row name and each seat id appears once. Seat types are checked by the request schema."""
        rows = Counter(row.row for row in self.layout)
        seats = Counter(seat_id(row.row, seat.number) for row in self.layout for seat in row.seats)
        duplicate_rows = sorted(name for name, n in rows.items() if n > 1)
        duplicate_seats = sorted(sid for sid, n in seats.items() if n > 1)
        if duplicate_rows or duplicate_seats:
            raise ValidationFailed(
                "Every row and seat of a hall must be unique",
                code="duplicate_seats",
                details={"rows": duplicate_rows, "seats": duplicate_seats},
            )


@dataclass
class CastMember:
    name: str
    character: str


@dataclass
class Movie:
    id: ObjectId
    title: str
    description: str
    genres: list[str]
    duration_min: int
    age_rating: AgeRating
    release_date: date
    languages: list[str]
    poster_url: str | None = None
    cast: list[CastMember] = field(default_factory=list)
    directors: list[str] = field(default_factory=list)
    version: int = 1
