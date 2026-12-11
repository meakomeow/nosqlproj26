"""Screenings and the 15-minute time grid (FR3).

A screening occupies its hall from its start until the film ends plus a cleaning gap,
rounded up to whole 15-minute slots. The screening document stores the start of each
slot it occupies, and a unique index on ``{hall_id, slots}`` makes MongoDB reject a
second screening that wants any of them, even when two admins save at the same moment.
"""

import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from bson import ObjectId

from app.domain.catalog import Format, Hall, Movie, SeatType
from app.domain.errors import Conflict, ValidationFailed

SLOT = timedelta(minutes=15)
CLEANING = timedelta(minutes=15)


class ScreeningStatus(StrEnum):
    SCHEDULED = "scheduled"
    CANCELLED = "cancelled"


def is_on_grid(moment: datetime) -> bool:
    """True if ``moment`` is a whole quarter hour: :00, :15, :30 or :45."""
    return moment.minute % 15 == 0 and moment.second == 0 and moment.microsecond == 0


def occupied_slots(starts_at: datetime, duration: timedelta) -> list[datetime]:
    """Starts of the 15-minute slots from ``starts_at`` until the hall is clean again."""
    count = math.ceil((duration + CLEANING) / SLOT)
    return [starts_at + i * SLOT for i in range(count)]


@dataclass
class Screening:
    id: ObjectId
    movie_id: ObjectId
    hall_id: ObjectId
    cinema_id: ObjectId
    starts_at: datetime
    ends_at: datetime
    format: Format
    language: str
    subtitles: str | None
    prices: dict[SeatType, Decimal]
    status: ScreeningStatus
    slots: list[datetime]
    version: int = 1

    @classmethod
    def plan(
        cls,
        *,
        movie: Movie,
        hall: Hall,
        starts_at: datetime,
        format: Format,
        language: str,
        subtitles: str | None,
        prices: dict[SeatType, Decimal],
        now: datetime,
    ) -> "Screening":
        """A new screening, after checking the rules that don't depend on other screenings."""
        starts_at = starts_at.astimezone(UTC)
        if not is_on_grid(starts_at):
            raise ValidationFailed("Screenings start at :00, :15, :30 or :45", code="not_on_grid")
        if starts_at <= now:
            raise ValidationFailed("The screening must start in the future", code="starts_in_past")
        if format not in hall.formats:
            raise ValidationFailed(
                f"Hall {hall.name} doesn't support {format}",
                code="format_not_supported",
                details={"hall_formats": hall.formats},
            )
        if language not in movie.languages:
            raise ValidationFailed(
                f"{movie.title} isn't available in {language}",
                code="language_not_available",
                details={"movie_languages": movie.languages},
            )
        duration = timedelta(minutes=movie.duration_min)
        return cls(
            id=ObjectId(),
            movie_id=movie.id,
            hall_id=hall.id,
            cinema_id=hall.cinema_id,
            starts_at=starts_at,
            ends_at=starts_at + duration,
            format=format,
            language=language,
            subtitles=subtitles,
            prices=prices,
            status=ScreeningStatus.SCHEDULED,
            slots=occupied_slots(starts_at, duration),
        )

    def has_started(self, now: datetime) -> bool:
        return self.starts_at <= now

    def ensure_on_sale(self, now: datetime) -> None:
        """Seats can be held and bought only while the screening is scheduled and hasn't started."""
        if self.status is ScreeningStatus.CANCELLED:
            raise Conflict("The screening is cancelled", code="screening_cancelled")
        if self.has_started(now):
            raise Conflict("The screening has already started", code="screening_started")
