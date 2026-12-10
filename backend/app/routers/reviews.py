from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.dependencies import Cache, CurrentUser, Reviews
from app.repositories.base import parse_object_id
from app.repositories.response_cache import rating_scope
from app.routers.schedule import CACHE_HEADER, mark_cache
from app.schemas.common import ErrorResponse
from app.schemas.reviews import RatingOut, ReviewIn, ReviewOut
from app.services.review_service import display_name

router = APIRouter(tags=["reviews"])


@router.post(
    "/movies/{movie_id}/reviews", summary="Review a movie you saw",
    status_code=status.HTTP_201_CREATED,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse, "description": "You haven't seen the movie here (`not_attended`)"},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse, "description": "You've already reviewed it (`already_reviewed`)"},
    },
)
async def add_review(movie_id: str, body: ReviewIn, user: CurrentUser, reviews: Reviews) -> ReviewOut:
    """Review a movie you saw: one of your tickets for it was scanned at the entrance (FR9). Once per movie."""
    review = await reviews.add_review(user, parse_object_id(movie_id, "movie"), body.rating, body.text)
    return ReviewOut.from_review(review, display_name(user))


@router.get("/movies/{movie_id}/reviews", summary="A movie's reviews", responses={404: {"model": ErrorResponse}})
async def list_reviews(
    movie_id: str,
    reviews: Reviews,
    limit: Annotated[int, Query(ge=1, le=100, description="Reviews per page")] = 20,
    before: Annotated[
        str | None, Query(description="Id of the last review you already have; returns the ones after it")
    ] = None,
) -> list[ReviewOut]:
    """The movie's reviews, newest first, a page at a time. Fewer than `limit` back means no more pages."""
    before_id = parse_object_id(before, "review") if before else None
    entries = await reviews.list_reviews(parse_object_id(movie_id, "movie"), limit, before_id)
    return [ReviewOut.from_entry(e) for e in entries]


@router.get(
    "/movies/{movie_id}/rating",
    summary="A movie's average rating",
    responses={200: {"headers": CACHE_HEADER}, 404: {"model": ErrorResponse}},
)
async def movie_rating(movie_id: str, response: Response, reviews: Reviews, cache: Cache) -> RatingOut:
    """The movie's average rating (FR9). Cached in Redis until the movie gets a new review."""
    movie_oid = parse_object_id(movie_id, "movie")

    async def build() -> dict:
        return RatingOut.from_rating(movie_oid, await reviews.rating(movie_oid)).model_dump(mode="json")

    body, hit = await cache.get_or_build("rating", build, scope=rating_scope(movie_oid))
    mark_cache(response, hit)
    return RatingOut.model_validate(body)
