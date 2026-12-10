from fastapi import APIRouter, status

from app.dependencies import CurrentUser, OptionalUser, Seats
from app.repositories.base import parse_object_id
from app.schemas.common import ErrorResponse
from app.schemas.orders import HoldOut, HoldRequest, SeatId, SeatMapOut

router = APIRouter(tags=["seats"])

LOGGED_IN = {401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}}


@router.get(
    "/screenings/{screening_id}/seats",
    summary="Seat map of a screening",
    responses={404: {"model": ErrorResponse}},
)
async def seat_map(screening_id: str, seats: Seats, user: OptionalUser) -> SeatMapOut:
    """The hall's seats with their prices and states: free, held, sold, or `yours` if you hold it (FR5).

    Works without logging in; with a session, your own holds show as `yours`.
    """
    seat_map = await seats.seat_map(parse_object_id(screening_id, "screening"), user.id if user else None)
    return SeatMapOut.from_map(seat_map)


@router.post(
    "/screenings/{screening_id}/holds", summary="Hold a seat for 10 minutes",
    status_code=status.HTTP_201_CREATED,
    responses={
        **LOGGED_IN,
        409: {
            "model": ErrorResponse,
            "description": "Held by someone else (`seat_held`), sold (`seat_sold`), more than 8 holds "
            "(`too_many_holds`), or the screening is cancelled or has started",
        },
        422: {"model": ErrorResponse, "description": "The hall has no such seat (`unknown_seats`)"},
    },
)
async def hold_seat(screening_id: str, body: HoldRequest, user: CurrentUser, seats: Seats) -> HoldOut:
    """Hold a seat for 10 minutes while you choose (FR5). Holding it again restarts the 10 minutes.

    The hold is a Redis key set with `SET NX EX`, so only one user can hold a seat.
    """
    expires_in = await seats.hold(parse_object_id(screening_id, "screening"), body.seat, user.id)
    return HoldOut(seat=body.seat, expires_in=expires_in)


@router.delete(
    "/screenings/{screening_id}/holds/{seat}", summary="Release a held seat",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={**LOGGED_IN, 409: {"model": ErrorResponse, "description": "You don't hold this seat (`seat_not_held`)"}},
)
async def release_seat(screening_id: str, seat: SeatId, user: CurrentUser, seats: Seats) -> None:
    """Release a seat you hold. Only the user holding a seat can release it."""
    await seats.release(parse_object_id(screening_id, "screening"), seat, user.id)
