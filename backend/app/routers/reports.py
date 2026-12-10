"""Admin analytics reports (FR12). Each is cached in Redis for a short time."""

from collections.abc import Awaitable, Callable
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel

from app.dependencies import Admin, Cache, Reports
from app.domain.errors import ValidationFailed
from app.repositories.response_cache import REPORTS
from app.routers.cinemas import ADMIN_ERRORS
from app.routers.schedule import CACHE_HEADER
from app.schemas.common import ErrorResponse, ObjectIdStr
from app.schemas.reports import (
    AudienceReport,
    FunnelReport,
    OccupancyBy,
    OccupancyReport,
    Period,
    PopularReport,
    RegistrationReport,
    SalesGroup,
    SalesReport,
    TicketPriceReport,
)

router = APIRouter(
    prefix="/admin/reports",
    tags=["reports"],
    responses={
        503: {
            "model": ErrorResponse,
            "description": "ClickHouse doesn't answer (`analytics_unavailable`), or setup isn't done (`database_not_ready`)",
        }
    },
)

RESPONSES = {**ADMIN_ERRORS, 200: {"headers": CACHE_HEADER}}
From = Annotated[date | None, Query(alias="from", description="First day, in the cinemas' time zone; 90 days ago if left out")]
To = Annotated[date | None, Query(alias="to", description="Last day (inclusive); today if left out")]


async def cached[M: BaseModel](
    response: Response, cache: Cache, name: str, model: type[M], build: Callable[[], Awaitable[M]]
) -> M:
    async def build_json() -> dict:
        return (await build()).model_dump(mode="json")

    body, hit = await cache.get_or_build(name, build_json, scope=REPORTS)
    response.headers["X-Cache"] = "HIT" if hit else "MISS"
    return model.model_validate(body)


def days(reports: Reports, date_from: date | None, date_to: date | None) -> tuple[date, date]:
    default_from, default_to = reports.default_range()
    start, end = date_from or default_from, date_to or default_to
    if end < start:
        raise ValidationFailed("`to` must not be before `from`", code="bad_range")
    if (end - start).days > 3 * 366:
        raise ValidationFailed("A report covers at most 3 years", code="bad_range")
    return start, end


@router.get("/sales", summary="Tickets sold and revenue", responses=RESPONSES)
async def sales(
    response: Response,
    _: Admin,
    reports: Reports,
    cache: Cache,
    date_from: From = None,
    date_to: To = None,
    period: Period = Period.DAY,
    group_by: SalesGroup = SalesGroup.NONE,
) -> SalesReport:
    """Tickets sold and revenue by day, week or month, optionally per cinema or movie. Refunds are subtracted."""
    start, end = days(reports, date_from, date_to)
    return await cached(
        response, cache, f"sales:{start}:{end}:{period}:{group_by}", SalesReport,
        lambda: reports.sales(start, end, period, group_by),
    )


@router.get("/occupancy", summary="Share of seats sold", responses=RESPONSES)
async def occupancy(
    response: Response,
    _: Admin,
    reports: Reports,
    cache: Cache,
    date_from: From = None,
    date_to: To = None,
    by: OccupancyBy = OccupancyBy.HALL,
) -> OccupancyReport:
    """Share of seats sold by screening, hall, weekday or hour of the start. Cancelled screenings are left out."""
    start, end = days(reports, date_from, date_to)
    return await cached(
        response, cache, f"occupancy:{start}:{end}:{by}", OccupancyReport, lambda: reports.occupancy(start, end, by)
    )


@router.get("/popular", summary="Most popular movies and genres", responses=RESPONSES)
async def popular(
    response: Response,
    _: Admin,
    reports: Reports,
    cache: Cache,
    date_from: From = None,
    date_to: To = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
) -> PopularReport:
    """Most popular movies and genres by tickets sold."""
    start, end = days(reports, date_from, date_to)
    return await cached(
        response, cache, f"popular:{start}:{end}:{limit}", PopularReport, lambda: reports.popular(start, end, limit)
    )


@router.get("/funnel", summary="Views, holds and purchases", responses=RESPONSES)
async def funnel(
    response: Response,
    _: Admin,
    reports: Reports,
    cache: Cache,
    date_from: From = None,
    date_to: To = None,
    movie_id: ObjectIdStr | None = None,
) -> FunnelReport:
    """Movie page views, seat holds and purchases, and the share of holds that never became a purchase."""
    start, end = days(reports, date_from, date_to)
    return await cached(
        response, cache, f"funnel:{start}:{end}:{movie_id or '*'}", FunnelReport,
        lambda: reports.funnel(start, end, movie_id),
    )


@router.get("/ticket-prices", summary="Average ticket price and seat types sold", responses=RESPONSES)
async def ticket_prices(
    response: Response, _: Admin, reports: Reports, cache: Cache, date_from: From = None, date_to: To = None
) -> TicketPriceReport:
    """Average price of a sold ticket and the mix of seat types sold."""
    start, end = days(reports, date_from, date_to)
    return await cached(
        response, cache, f"ticket-prices:{start}:{end}", TicketPriceReport, lambda: reports.ticket_prices(start, end)
    )


@router.get("/audience", summary="Tickets by age group and genre", responses=RESPONSES)
async def audience(
    response: Response, _: Admin, reports: Reports, cache: Cache, date_from: From = None, date_to: To = None
) -> AudienceReport:
    """Tickets sold by the buyer's age group and the movie's genre."""
    start, end = days(reports, date_from, date_to)
    return await cached(response, cache, f"audience:{start}:{end}", AudienceReport, lambda: reports.audience(start, end))


@router.get("/registrations", summary="New accounts over time", responses=RESPONSES)
async def registrations(
    response: Response,
    _: Admin,
    reports: Reports,
    cache: Cache,
    date_from: From = None,
    date_to: To = None,
    period: Period = Period.DAY,
) -> RegistrationReport:
    """New user registrations by day, week or month."""
    start, end = days(reports, date_from, date_to)
    return await cached(
        response, cache, f"registrations:{start}:{end}:{period}", RegistrationReport,
        lambda: reports.registrations(start, end, period),
    )
