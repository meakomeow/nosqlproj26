from bson import ObjectId
from fastapi import APIRouter, status

from app.dependencies import Admin, Catalog
from app.repositories.base import parse_object_id
from app.schemas.catalog import CinemaIn, CinemaOut, CinemaUpdate, HallIn, HallOut, HallUpdate
from app.schemas.common import ErrorResponse

router = APIRouter(tags=["cinemas"])

ADMIN_ERRORS = {401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}}
VERSION_CONFLICT = {409: {"model": ErrorResponse, "description": "Someone changed it since you read it (`version_conflict`)"}}


# Public


@router.get("/cinemas", summary="List cinemas")
async def list_cinemas(catalog: Catalog, city: str | None = None) -> list[CinemaOut]:
    """All cinemas, optionally in one city."""
    return [CinemaOut.from_cinema(c) for c in await catalog.list_cinemas(city)]


@router.get("/cinemas/{cinema_id}", summary="Get a cinema", responses={404: {"model": ErrorResponse}})
async def get_cinema(cinema_id: str, catalog: Catalog) -> CinemaOut:
    """The cinema's address and opening hours, with the `version` to send when editing it."""
    return CinemaOut.from_cinema(await catalog.get_cinema(parse_object_id(cinema_id, "cinema")))


@router.get("/cinemas/{cinema_id}/halls", summary="List a cinema's halls", responses={404: {"model": ErrorResponse}})
async def list_halls(cinema_id: str, catalog: Catalog) -> list[HallOut]:
    """The cinema's halls with their seat layouts."""
    return [HallOut.from_hall(h) for h in await catalog.list_halls(parse_object_id(cinema_id, "cinema"))]


@router.get("/halls/{hall_id}", summary="Get a hall with its seat layout", responses={404: {"model": ErrorResponse}})
async def get_hall(hall_id: str, catalog: Catalog) -> HallOut:
    """The hall's formats and seat layout: rows of numbered seats, each standard, VIP or wheelchair."""
    return HallOut.from_hall(await catalog.get_hall(parse_object_id(hall_id, "hall")))


# Admin


@router.post(
    "/admin/cinemas", summary="Add a cinema",
    tags=["admin"],
    status_code=status.HTTP_201_CREATED,
    responses={**ADMIN_ERRORS, 409: {"model": ErrorResponse, "description": "Name taken in this city"}},
)
async def create_cinema(body: CinemaIn, _: Admin, catalog: Catalog) -> CinemaOut:
    """Add a cinema. Its name must be unique within the city."""
    return CinemaOut.from_cinema(await catalog.create_cinema(body.to_cinema(ObjectId())))


@router.put(
    "/admin/cinemas/{cinema_id}",
    summary="Edit a cinema",
    tags=["admin"],
    responses={**ADMIN_ERRORS, **VERSION_CONFLICT},
)
async def update_cinema(cinema_id: str, body: CinemaUpdate, _: Admin, catalog: Catalog) -> CinemaOut:
    """Replace the cinema's details. Send the `version` you read."""
    cinema = body.to_cinema(parse_object_id(cinema_id, "cinema"))
    return CinemaOut.from_cinema(await catalog.update_cinema(cinema, body.version))


@router.delete(
    "/admin/cinemas/{cinema_id}", summary="Delete a cinema",
    tags=["admin"],
    status_code=status.HTTP_204_NO_CONTENT,
    responses={**ADMIN_ERRORS, 409: {"model": ErrorResponse, "description": "The cinema still has halls"}},
)
async def delete_cinema(cinema_id: str, _: Admin, catalog: Catalog) -> None:
    """Delete a cinema that has no halls left. Delete its halls first."""
    await catalog.delete_cinema(parse_object_id(cinema_id, "cinema"))


@router.post(
    "/admin/cinemas/{cinema_id}/halls", summary="Add a hall to a cinema",
    tags=["admin"],
    status_code=status.HTTP_201_CREATED,
    responses={**ADMIN_ERRORS, 409: {"model": ErrorResponse, "description": "Name taken in this cinema"}},
)
async def create_hall(cinema_id: str, body: HallIn, _: Admin, catalog: Catalog) -> HallOut:
    """Add a hall with its seat layout. Seat ids must be unique (422 `duplicate_seats`)."""
    hall = body.to_hall(ObjectId(), parse_object_id(cinema_id, "cinema"))
    return HallOut.from_hall(await catalog.create_hall(hall))


@router.put(
    "/admin/halls/{hall_id}", summary="Edit a hall",
    tags=["admin"],
    responses={
        **ADMIN_ERRORS,
        409: {
            "model": ErrorResponse,
            "description": "Someone changed it since you read it (`version_conflict`), or the seats would change "
            "while the hall has upcoming screenings (`hall_has_screenings`)",
        },
    },
)
async def update_hall(hall_id: str, body: HallUpdate, _: Admin, catalog: Catalog) -> HallOut:
    """Replace the hall's name, formats and layout. Send the `version` you read.

    The seats can change only while the hall has no upcoming screenings.
    """
    hall = await catalog.update_hall(
        parse_object_id(hall_id, "hall"),
        name=body.name,
        formats=body.formats,
        layout=body.domain_layout(),
        read_version=body.version,
    )
    return HallOut.from_hall(hall)


@router.delete(
    "/admin/halls/{hall_id}", summary="Delete a hall",
    tags=["admin"],
    status_code=status.HTTP_204_NO_CONTENT,
    responses={**ADMIN_ERRORS, 409: {"model": ErrorResponse, "description": "The hall has screenings"}},
)
async def delete_hall(hall_id: str, _: Admin, catalog: Catalog) -> None:
    """Delete a hall without screenings, past or upcoming: their tickets refer to it."""
    await catalog.delete_hall(parse_object_id(hall_id, "hall"))
