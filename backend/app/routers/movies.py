from typing import Annotated

from bson import ObjectId
from fastapi import APIRouter, Query, status

from app.dependencies import Admin, Catalog
from app.repositories.base import parse_object_id
from app.routers.cinemas import ADMIN_ERRORS, VERSION_CONFLICT
from app.schemas.catalog import MovieIn, MovieOut, MovieUpdate
from app.schemas.common import ErrorResponse

router = APIRouter(tags=["movies"])


@router.get("/movies", summary="List movies")
async def list_movies(catalog: Catalog, genre: str | None = None) -> list[MovieOut]:
    """All movies, newest first, optionally of one genre."""
    return [MovieOut.from_movie(m) for m in await catalog.list_movies(genre)]


@router.get(
    "/movies/search",
    summary="Search movies",
    responses={503: {"model": ErrorResponse, "description": "Elasticsearch isn't reachable (`search_unavailable`)"}},
)
async def search_movies(
    catalog: Catalog,
    q: Annotated[
        str,
        Query(
            min_length=1,
            max_length=100,
            description="Words from the title, description, cast, directors or genres. Typos are fine, "
            "and the last word may be unfinished.",
            examples=["interstelar", "nolan drama"],
        ),
    ],
    genre: Annotated[str | None, Query(description="Only movies of this genre")] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> list[MovieOut]:
    """Full-text movie search in Elasticsearch, best match first (FR13).

    Every word has to match somewhere. A title match ranks above a cast, director or genre match,
    which ranks above a match in the description.
    """
    text = q.strip()
    if not text:
        return []
    return [MovieOut.from_movie(m) for m in await catalog.search_movies(text, genre, limit)]


@router.get("/movies/{movie_id}", summary="Get a movie", responses={404: {"model": ErrorResponse}})
async def get_movie(movie_id: str, catalog: Catalog) -> MovieOut:
    """The movie's details, with the `version` to send when editing it."""
    return MovieOut.from_movie(await catalog.get_movie(parse_object_id(movie_id, "movie")))


@router.post(
    "/admin/movies",
    summary="Add a movie",
    tags=["admin"],
    status_code=status.HTTP_201_CREATED,
    responses=ADMIN_ERRORS,
)
async def create_movie(body: MovieIn, _: Admin, catalog: Catalog) -> MovieOut:
    """Add a movie to the catalogue. Screenings can then be scheduled for it."""
    return MovieOut.from_movie(await catalog.create_movie(body.to_movie(ObjectId())))


@router.put(
    "/admin/movies/{movie_id}",
    summary="Edit a movie",
    tags=["admin"],
    responses={**ADMIN_ERRORS, **VERSION_CONFLICT},
)
async def update_movie(movie_id: str, body: MovieUpdate, _: Admin, catalog: Catalog) -> MovieOut:
    """Replace the movie's details. Send the `version` you read."""
    movie = body.to_movie(parse_object_id(movie_id, "movie"))
    return MovieOut.from_movie(await catalog.update_movie(movie, body.version))


@router.delete(
    "/admin/movies/{movie_id}", summary="Delete a movie",
    tags=["admin"],
    status_code=status.HTTP_204_NO_CONTENT,
    responses={**ADMIN_ERRORS, 409: {"model": ErrorResponse, "description": "The movie has screenings"}},
)
async def delete_movie(movie_id: str, _: Admin, catalog: Catalog) -> None:
    """Delete a movie that has no screenings."""
    await catalog.delete_movie(parse_object_id(movie_id, "movie"))
