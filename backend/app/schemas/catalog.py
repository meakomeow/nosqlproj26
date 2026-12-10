from datetime import date
from typing import Annotated

from bson import ObjectId
from pydantic import BaseModel, Field, StringConstraints, field_validator

from app.domain.catalog import AgeRating, CastMember, Cinema, Format, Hall, Movie, OpeningHours, Row, Seat, SeatType
from app.schemas.common import RequestModel, Version, example, text, unique

Name = text(200)
ShortName = text(100)
Tag = text(50)
Clock = Annotated[str, StringConstraints(pattern="^([01][0-9]|2[0-3]):[0-5][0-9]$")]
RowName = Annotated[str, StringConstraints(pattern="^[A-Z]{1,2}$")]


# Cinemas


class OpeningHoursBody(RequestModel):
    open: Clock = Field(examples=["10:00"])
    close: Clock = Field(examples=["23:30"])


class CinemaIn(RequestModel):
    model_config = example(
        {
            "name": "Aurora Cinema",
            "city": "Vilnius",
            "address": "Gedimino pr. 1",
            "opening_hours": {"open": "10:00", "close": "23:30"},
        }
    )

    name: Name
    city: ShortName
    address: Name
    opening_hours: OpeningHoursBody

    def to_cinema(self, cinema_id: ObjectId) -> Cinema:
        return Cinema(
            id=cinema_id,
            name=self.name,
            city=self.city,
            address=self.address,
            opening_hours=OpeningHours(open=self.opening_hours.open, close=self.opening_hours.close),
        )


class CinemaUpdate(CinemaIn):
    model_config = example(
        {
            "name": "Aurora Cinema",
            "city": "Vilnius",
            "address": "Gedimino pr. 1",
            "opening_hours": {"open": "10:00", "close": "23:30"},
            "version": 1,
        }
    )

    version: Version


class CinemaOut(BaseModel):
    id: str
    name: str
    city: str
    address: str
    opening_hours: OpeningHoursBody
    version: int

    @classmethod
    def from_cinema(cls, cinema: Cinema) -> "CinemaOut":
        return cls(
            id=str(cinema.id),
            name=cinema.name,
            city=cinema.city,
            address=cinema.address,
            opening_hours=OpeningHoursBody(open=cinema.opening_hours.open, close=cinema.opening_hours.close),
            version=cinema.version,
        )


# Halls


class SeatBody(RequestModel):
    number: int = Field(ge=1, le=999)
    type: SeatType = SeatType.STANDARD


class RowBody(RequestModel):
    row: RowName = Field(examples=["A"])
    seats: list[SeatBody] = Field(min_length=1, max_length=100)


class HallIn(RequestModel):
    model_config = example(
        {
            "name": "Hall 4",
            "formats": ["2D", "3D"],
            "layout": [
                {"row": "A", "seats": [{"number": 1, "type": "wheelchair"}, {"number": 2}, {"number": 3}]},
                {"row": "B", "seats": [{"number": 1}, {"number": 2}, {"number": 3}]},
                {"row": "C", "seats": [{"number": 1, "type": "vip"}, {"number": 2, "type": "vip"}]},
            ],
        }
    )

    name: ShortName
    formats: list[Format] = Field(min_length=1, examples=[["2D", "3D"]])
    layout: list[RowBody] = Field(
        min_length=1,
        max_length=50,
        description="Rows of seats. Seat ids (`row-number`, for example `E-7`) must be unique.",
    )

    @field_validator("formats")
    @classmethod
    def drop_repeated_formats(cls, formats: list[Format]) -> list[Format]:
        return unique(formats)

    def domain_layout(self) -> list[Row]:
        return [Row(row=r.row, seats=[Seat(number=s.number, type=s.type) for s in r.seats]) for r in self.layout]

    def to_hall(self, hall_id: ObjectId, cinema_id: ObjectId) -> Hall:
        return Hall(id=hall_id, cinema_id=cinema_id, name=self.name, formats=self.formats, layout=self.domain_layout())


class HallUpdate(HallIn):
    model_config = example(
        {
            "name": "Hall 4",
            "formats": ["2D", "3D"],
            "layout": [
                {"row": "A", "seats": [{"number": 1, "type": "wheelchair"}, {"number": 2}, {"number": 3}]},
                {"row": "B", "seats": [{"number": 1}, {"number": 2}, {"number": 3}]},
                {"row": "C", "seats": [{"number": 1, "type": "vip"}, {"number": 2, "type": "vip"}]},
            ],

            "version": 1,
        }
    )

    version: Version


class HallOut(BaseModel):
    id: str
    cinema_id: str
    name: str
    formats: list[Format]
    layout: list[RowBody]
    seat_count: int
    version: int

    @classmethod
    def from_hall(cls, hall: Hall) -> "HallOut":
        return cls(
            id=str(hall.id),
            cinema_id=str(hall.cinema_id),
            name=hall.name,
            formats=hall.formats,
            layout=[
                RowBody(row=r.row, seats=[SeatBody(number=s.number, type=s.type) for s in r.seats]) for r in hall.layout
            ],
            seat_count=hall.seat_count,
            version=hall.version,
        )


# Movies


class CastMemberBody(RequestModel):
    name: Name
    character: Name


class MovieIn(RequestModel):
    model_config = example(
        {
            "title": "Northern River",
            "description": "Two sisters sail a borrowed boat to the sea.",
            "genres": ["drama", "family"],
            "duration_min": 112,
            "age_rating": "N-7",
            "release_date": "2026-11-20",
            "languages": ["lt", "en"],
            "poster_url": None,
            "cast": [{"name": "Ona Petraitė", "character": "Ieva"}],
            "directors": ["Gabija Jankauskas"],
        }
    )

    title: Name
    description: text(5000)
    genres: list[Tag] = Field(max_length=10, examples=[["drama", "sci-fi"]])
    duration_min: int = Field(ge=1, le=600, examples=[120])
    age_rating: AgeRating
    release_date: date
    languages: list[Tag] = Field(min_length=1, max_length=20, description="Audio languages, for example `en`")
    poster_url: Annotated[str, StringConstraints(pattern="^https?://", max_length=1000)] | None = None
    cast: list[CastMemberBody] = Field(default=[], max_length=50)
    directors: list[Name] = Field(default=[], max_length=10)

    @field_validator("genres", "languages")
    @classmethod
    def drop_repeats(cls, items: list[str]) -> list[str]:
        return unique(items)

    def to_movie(self, movie_id: ObjectId) -> Movie:
        return Movie(
            id=movie_id,
            title=self.title,
            description=self.description,
            genres=self.genres,
            duration_min=self.duration_min,
            age_rating=self.age_rating,
            release_date=self.release_date,
            languages=self.languages,
            poster_url=self.poster_url,
            cast=[CastMember(name=m.name, character=m.character) for m in self.cast],
            directors=self.directors,
        )


class MovieUpdate(MovieIn):
    model_config = example(
        {
            "title": "Northern River",
            "description": "Two sisters sail a borrowed boat to the sea.",
            "genres": ["drama", "family"],
            "duration_min": 112,
            "age_rating": "N-7",
            "release_date": "2026-11-20",
            "languages": ["lt", "en"],
            "poster_url": None,
            "cast": [{"name": "Ona Petraitė", "character": "Ieva"}],
            "directors": ["Gabija Jankauskas"],

            "version": 1,
        }
    )

    version: Version


class MovieOut(BaseModel):
    id: str
    title: str
    description: str
    genres: list[str]
    duration_min: int
    age_rating: AgeRating
    release_date: date
    languages: list[str]
    poster_url: str | None
    cast: list[CastMemberBody]
    directors: list[str]
    version: int

    @classmethod
    def from_movie(cls, movie: Movie) -> "MovieOut":
        return cls(
            id=str(movie.id),
            title=movie.title,
            description=movie.description,
            genres=movie.genres,
            duration_min=movie.duration_min,
            age_rating=movie.age_rating,
            release_date=movie.release_date,
            languages=movie.languages,
            poster_url=movie.poster_url,
            cast=[CastMemberBody(name=m.name, character=m.character) for m in movie.cast],
            directors=movie.directors,
            version=movie.version,
        )
