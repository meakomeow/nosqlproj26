from datetime import date
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, Field


class Period(StrEnum):
    DAY = "day"
    WEEK = "week"
    MONTH = "month"


class SalesGroup(StrEnum):
    NONE = "none"
    CINEMA = "cinema"
    MOVIE = "movie"


class OccupancyBy(StrEnum):
    SCREENING = "screening"
    HALL = "hall"
    WEEKDAY = "weekday"
    HOUR = "hour"


class Range(BaseModel):
    date_from: date
    date_to: date = Field(description="Inclusive")
    timezone: str


class SalesRow(BaseModel):
    period: date
    key: str | None = Field(description="Cinema or movie id when grouped, else null")
    name: str | None
    tickets: int = Field(description="Sold minus refunded")
    revenue: Decimal = Field(description="Paid minus refunded")


class SalesReport(Range):
    period: Period
    group_by: SalesGroup
    rows: list[SalesRow]


class OccupancyRow(BaseModel):
    key: str
    label: str
    screenings: int
    seats: int
    sold: int
    occupancy_percent: float


class OccupancyReport(Range):
    by: OccupancyBy
    rows: list[OccupancyRow]


class PopularMovie(BaseModel):
    movie_id: str
    title: str | None
    tickets: int
    revenue: Decimal


class PopularGenre(BaseModel):
    genre: str
    tickets: int


class PopularReport(Range):
    movies: list[PopularMovie]
    genres: list[PopularGenre]


class FunnelReport(Range):
    movie_id: str | None
    movie_views: int
    holds: int = Field(description="Users who held seats of a screening (one per user and screening)")
    purchases: int = Field(description="Of those, how many bought tickets for that screening")
    holds_without_purchase: int
    abandoned_percent: float = Field(description="Share of holds that never became a purchase")


class SeatTypeShare(BaseModel):
    seat_type: str
    tickets: int
    percent: float


class TicketPriceReport(Range):
    orders: int
    tickets: int
    average_order_total: Decimal | None
    seat_types: list[SeatTypeShare]


class AudienceRow(BaseModel):
    age_group: str
    genre: str
    tickets: int


class AudienceReport(Range):
    rows: list[AudienceRow]


class RegistrationRow(BaseModel):
    period: date
    registrations: int


class RegistrationReport(Range):
    period: Period
    rows: list[RegistrationRow]
