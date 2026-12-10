from bson import ObjectId
from fastapi import APIRouter, status

from app.dependencies import Admin, Catalog
from app.repositories.base import parse_object_id
from app.routers.cinemas import ADMIN_ERRORS, VERSION_CONFLICT
from app.schemas.catalog import MovieIn, MovieOut, MovieUpdate
from app.schemas.common import ErrorResponse

router = APIRouter(tags=["movies"])


@router.get("/movies")
async def list_movies(catalog: Catalog, genre: str | None = None) -> list[MovieOut]:
    """All movies, newest first, optionally of one genre."""
    return [MovieOut.from_movie(m) for m in await catalog.list_movies(genre)]


@router.get("/movies/{movie_id}", responses={404: {"model": ErrorResponse}})
async def get_movie(movie_id: str, catalog: Catalog) -> MovieOut:
    return MovieOut.from_movie(await catalog.get_movie(parse_object_id(movie_id, "movie")))


@router.post("/admin/movies", tags=["admin"], status_code=status.HTTP_201_CREATED, responses=ADMIN_ERRORS)
async def create_movie(body: MovieIn, _: Admin, catalog: Catalog) -> MovieOut:
    return MovieOut.from_movie(await catalog.create_movie(body.to_movie(ObjectId())))


@router.put("/admin/movies/{movie_id}", tags=["admin"], responses={**ADMIN_ERRORS, **VERSION_CONFLICT})
async def update_movie(movie_id: str, body: MovieUpdate, _: Admin, catalog: Catalog) -> MovieOut:
    """Replace the movie's details. Send the `version` you read."""
    movie = body.to_movie(parse_object_id(movie_id, "movie"))
    return MovieOut.from_movie(await catalog.update_movie(movie, body.version))


@router.delete(
    "/admin/movies/{movie_id}",
    tags=["admin"],
    status_code=status.HTTP_204_NO_CONTENT,
    responses={**ADMIN_ERRORS, 409: {"model": ErrorResponse, "description": "The movie has screenings"}},
)
async def delete_movie(movie_id: str, _: Admin, catalog: Catalog) -> None:
    await catalog.delete_movie(parse_object_id(movie_id, "movie"))
