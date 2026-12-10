from fastapi import APIRouter, Response, status

from app.dependencies import Account, CurrentUser
from app.repositories.base import parse_object_id
from app.schemas.account import AccountExportOut
from app.schemas.catalog import MovieOut
from app.schemas.common import ErrorResponse

router = APIRouter(tags=["account"])


@router.get("/users/me/watchlist", summary="Your watchlist", responses={401: {"model": ErrorResponse}})
async def watchlist(user: CurrentUser, account: Account) -> list[MovieOut]:
    """Your watchlist, in the order you added the movies (FR10)."""
    return [MovieOut.from_movie(m) for m in await account.watchlist(user.id)]


@router.put(
    "/users/me/watchlist/{movie_id}",
    summary="Add a movie to your watchlist",
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def add_to_watchlist(movie_id: str, user: CurrentUser, account: Account) -> list[MovieOut]:
    """Add a movie to your watchlist. Adding it again changes nothing. Returns the whole list."""
    movies = await account.add_to_watchlist(user.id, parse_object_id(movie_id, "movie"))
    return [MovieOut.from_movie(m) for m in movies]


@router.delete(
    "/users/me/watchlist/{movie_id}",
    summary="Remove a movie from your watchlist",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={401: {"model": ErrorResponse}},
)
async def remove_from_watchlist(movie_id: str, user: CurrentUser, account: Account) -> None:
    """Remove a movie from your watchlist. Removing one that isn't there is fine too."""
    await account.remove_from_watchlist(user.id, parse_object_id(movie_id, "movie"))


@router.get("/users/me/export", summary="Download all your data (JSON)", responses={401: {"model": ErrorResponse}})
async def export_data(response: Response, user: CurrentUser, account: Account) -> AccountExportOut:
    """Download everything we keep about you as one JSON file (FR11): profile, orders with tickets,
    reviews and watchlist."""
    export = AccountExportOut.from_export(await account.export(user))
    filename = f"cinema-data-{export.exported_at:%Y-%m-%d}.json"
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return export
