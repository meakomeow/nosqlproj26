from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.config import settings
from app.dependencies import Admin, Cache, Events, Schedule, Viewer
from app.repositories.base import parse_object_id
from app.routers.cinemas import ADMIN_ERRORS
from app.schemas.catalog import MovieOut
from app.schemas.common import ErrorResponse
from app.schemas.screenings import MoviePageResponse, ScheduleItem, ScheduleResponse, ScreeningCreate, ScreeningOut

router = APIRouter(tags=["schedule"])

CACHE_HEADER = {"X-Cache": {"description": "`HIT` if the response came from the Redis cache, else `MISS`"}}


def mark_cache(response: Response, hit: bool) -> None:
    response.headers["X-Cache"] = "HIT" if hit else "MISS"


@router.get("/schedule", summary="Schedule for one day", responses={200: {"headers": CACHE_HEADER}})
async def get_schedule(
    response: Response,
    schedule: Schedule,
    cache: Cache,
    events: Events,
    user: Viewer,
    on: Annotated[date | None, Query(alias="date", description="A day in the cinemas' time zone; today if left out")] = None,
    cinema_id: str | None = None,
    movie_id: str | None = None,
) -> ScheduleResponse:
    """Screenings on one day, optionally in one cinema or of one movie (FR4). Cached in Redis."""
    day = on or schedule.today()
    cinema = parse_object_id(cinema_id, "cinema") if cinema_id else None
    movie = parse_object_id(movie_id, "movie") if movie_id else None

    async def build() -> dict:
        entries = await schedule.schedule(day, cinema_id=cinema, movie_id=movie)
        result = ScheduleResponse(
            date=day, timezone=settings.timezone, screenings=[ScheduleItem.from_entry(e) for e in entries]
        )
        return result.model_dump(mode="json")

    events.schedule_view(user, cinema, movie)
    body, hit = await cache.get_or_build(f"schedule:{day.isoformat()}:{cinema or '*'}:{movie or '*'}", build)
    mark_cache(response, hit)
    return ScheduleResponse.model_validate(body)


@router.get(
    "/movies/{movie_id}/page",
    summary="Movie page with upcoming screenings",
    responses={200: {"headers": CACHE_HEADER}, 404: {"model": ErrorResponse}},
)
async def movie_page(
    movie_id: str, response: Response, schedule: Schedule, cache: Cache, events: Events, user: Viewer
) -> MoviePageResponse:
    """A movie with its screenings in the next 14 days (FR4). Cached in Redis."""
    movie_oid = parse_object_id(movie_id, "movie")

    async def build() -> dict:
        movie, entries = await schedule.movie_page(movie_oid)
        page = MoviePageResponse(
            movie=MovieOut.from_movie(movie), screenings=[ScheduleItem.from_entry(e) for e in entries]
        )
        return page.model_dump(mode="json")

    body, hit = await cache.get_or_build(f"movie-page:{movie_oid}", build)
    mark_cache(response, hit)
    events.movie_view(str(movie_oid), body["movie"]["genres"], user)
    return MoviePageResponse.model_validate(body)


@router.get("/screenings/{screening_id}", summary="Get a screening", responses={404: {"model": ErrorResponse}})
async def get_screening(screening_id: str, schedule: Schedule) -> ScreeningOut:
    """When and where a screening is, its format, language and prices."""
    return ScreeningOut.from_screening(await schedule.get_screening(parse_object_id(screening_id, "screening")))


@router.post(
    "/admin/screenings", summary="Schedule a screening",
    tags=["admin"],
    status_code=status.HTTP_201_CREATED,
    responses={
        **ADMIN_ERRORS,
        409: {"model": ErrorResponse, "description": "The hall is busy at this time (`hall_busy`)"},
        422: {"model": ErrorResponse, "description": "Off the 15-minute grid, in the past, or wrong format or language"},
    },
)
async def create_screening(body: ScreeningCreate, _: Admin, schedule: Schedule) -> ScreeningOut:
    """Schedule a screening (FR3).

    The hall is occupied from the start until the film ends plus 15 minutes of cleaning,
    rounded up to the 15-minute grid. Overlapping another scheduled screening in the hall is a 409.
    """
    return ScreeningOut.from_screening(await schedule.create_screening(body.to_new_screening()))


@router.post(
    "/admin/screenings/{screening_id}/cancel", summary="Cancel a screening and refund its orders",
    tags=["admin"],
    responses={**ADMIN_ERRORS, 409: {"model": ErrorResponse, "description": "Already cancelled or started"}},
)
async def cancel_screening(screening_id: str, _: Admin, schedule: Schedule) -> ScreeningOut:
    """Cancel a screening that hasn't started. Its time in the hall becomes free."""
    screening = await schedule.cancel_screening(parse_object_id(screening_id, "screening"))
    return ScreeningOut.from_screening(screening)
