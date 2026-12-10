from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from bson import ObjectId
from pydantic import AwareDatetime, BaseModel, Field

from app.domain.catalog import AgeRating, Format, SeatType
from app.domain.screening import Screening, ScreeningStatus
from app.schemas.catalog import MovieOut
from app.schemas.common import ObjectIdStr, RequestModel, text, example
from app.services.schedule_service import NewScreening, ScheduleEntry

Price = Annotated[Decimal, Field(ge=0, max_digits=7, decimal_places=2, examples=["9.50"])]


class PricesBody(RequestModel):
    """Ticket price for each seat type."""

    standard: Price
    vip: Price
    wheelchair: Price

    def to_dict(self) -> dict[SeatType, Decimal]:
        return {SeatType.STANDARD: self.standard, SeatType.VIP: self.vip, SeatType.WHEELCHAIR: self.wheelchair}

    @classmethod
    def from_dict(cls, prices: dict[SeatType, Decimal]) -> "PricesBody":
        return cls(**{seat_type.value: price for seat_type, price in prices.items()})


class ScreeningCreate(RequestModel):
    model_config = example(
        {
            "movie_id": "6759a1f04c1e2b3a4d5e6f71",
            "hall_id": "6759a1f04c1e2b3a4d5e6f72",
            "starts_at": "2027-01-15T19:30:00+02:00",
            "format": "2D",
            "language": "en",
            "subtitles": "lt",
            "prices": {"standard": "8.50", "vip": "12.00", "wheelchair": "6.50"},
        }
    )

    movie_id: ObjectIdStr
    hall_id: ObjectIdStr
    starts_at: AwareDatetime = Field(
        description="With a time zone. Must be in the future and on the 15-minute grid.",
        examples=["2027-01-15T19:30:00+02:00"],
    )
    format: Format
    language: text(50) = Field(description="One of the movie's languages", examples=["en"])
    subtitles: text(50) | None = Field(default=None, examples=["lt"])
    prices: PricesBody

    def to_new_screening(self) -> NewScreening:
        return NewScreening(
            movie_id=ObjectId(self.movie_id),
            hall_id=ObjectId(self.hall_id),
            starts_at=self.starts_at,
            format=self.format,
            language=self.language,
            subtitles=self.subtitles,
            prices=self.prices.to_dict(),
        )


class ScreeningOut(BaseModel):
    id: str
    movie_id: str
    hall_id: str
    cinema_id: str
    starts_at: datetime
    ends_at: datetime = Field(description="When the film ends. The hall is then cleaned for 15 minutes.")
    format: Format
    language: str
    subtitles: str | None
    prices: PricesBody
    status: ScreeningStatus
    version: int

    @classmethod
    def from_screening(cls, s: Screening) -> "ScreeningOut":
        return cls(
            id=str(s.id),
            movie_id=str(s.movie_id),
            hall_id=str(s.hall_id),
            cinema_id=str(s.cinema_id),
            starts_at=s.starts_at,
            ends_at=s.ends_at,
            format=s.format,
            language=s.language,
            subtitles=s.subtitles,
            prices=PricesBody.from_dict(s.prices),
            status=s.status,
            version=s.version,
        )


class ScheduleMovie(BaseModel):
    id: str
    title: str
    duration_min: int
    age_rating: AgeRating
    genres: list[str]


class ScheduleCinema(BaseModel):
    id: str
    name: str
    city: str


class ScheduleHall(BaseModel):
    id: str
    name: str


class ScheduleItem(BaseModel):
    id: str
    starts_at: datetime
    ends_at: datetime
    format: Format
    language: str
    subtitles: str | None
    prices: PricesBody
    movie: ScheduleMovie
    cinema: ScheduleCinema
    hall: ScheduleHall

    @classmethod
    def from_entry(cls, entry: ScheduleEntry) -> "ScheduleItem":
        s, movie, cinema, hall = entry.screening, entry.movie, entry.cinema, entry.hall
        return cls(
            id=str(s.id),
            starts_at=s.starts_at,
            ends_at=s.ends_at,
            format=s.format,
            language=s.language,
            subtitles=s.subtitles,
            prices=PricesBody.from_dict(s.prices),
            movie=ScheduleMovie(
                id=str(movie.id),
                title=movie.title,
                duration_min=movie.duration_min,
                age_rating=movie.age_rating,
                genres=movie.genres,
            ),
            cinema=ScheduleCinema(id=str(cinema.id), name=cinema.name, city=cinema.city),
            hall=ScheduleHall(id=str(hall.id), name=hall.name),
        )


class ScheduleResponse(BaseModel):
    date: date
    timezone: str
    screenings: list[ScheduleItem]


class MoviePageResponse(BaseModel):
    movie: MovieOut
    screenings: list[ScheduleItem] = Field(description="Upcoming screenings in the next 14 days")
