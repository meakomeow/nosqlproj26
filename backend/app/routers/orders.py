from bson import ObjectId
from fastapi import APIRouter, status

from app.dependencies import Admin, CurrentUser, Orders
from app.repositories.base import parse_object_id
from app.routers.cinemas import ADMIN_ERRORS
from app.schemas.common import ErrorResponse
from app.schemas.orders import CheckoutRequest, OrderOut, PromoCodeIn, PromoCodeOut

router = APIRouter(tags=["orders"])

LOGGED_IN = {401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}}


@router.post(
    "/orders", summary="Buy the seats you hold",
    status_code=status.HTTP_201_CREATED,
    responses={
        **LOGGED_IN,
        409: {
            "model": ErrorResponse,
            "description": "A seat is sold (`seats_taken`, with the seats), not held by you (`seats_not_held`), "
            "the promo code is used up (`promo_code_used_up`), or the screening is cancelled or has started",
        },
        422: {"model": ErrorResponse, "description": "Bad seats, more than 8 seats, or an expired promo code"},
    },
)
async def checkout(body: CheckoutRequest, user: CurrentUser, orders: Orders) -> OrderOut:
    """Buy the seats you hold, optionally with a promo code (FR6). Payment is simulated.

    The order and all its tickets are one MongoDB document. A unique index on the screening and
    seat (for paid orders) means a seat is sold only once, even when checkouts run at the same time.
    Each ticket gets a unique code for its QR code.
    """
    order = await orders.checkout(user, ObjectId(body.screening_id), body.seats, body.promo_code)
    return OrderOut.from_order(order)


@router.get("/orders", summary="Your orders and tickets", responses={401: {"model": ErrorResponse}})
async def my_orders(user: CurrentUser, orders: Orders) -> list[OrderOut]:
    """Your orders, newest first."""
    return [OrderOut.from_order(o) for o in await orders.list_orders(user)]


@router.get("/orders/{order_id}", summary="Get one of your orders", responses=LOGGED_IN)
async def get_order(order_id: str, user: CurrentUser, orders: Orders) -> OrderOut:
    """One of your orders with its tickets. Staff and admins can open any order."""
    return OrderOut.from_order(await orders.get_order(parse_object_id(order_id, "order"), user))


@router.post(
    "/orders/{order_id}/refund", summary="Cancel an order and get a refund",
    responses={
        **LOGGED_IN,
        409: {"model": ErrorResponse, "description": "Already refunded, or less than 2 hours before the screening"},
    },
)
async def refund(order_id: str, user: CurrentUser, orders: Orders) -> OrderOut:
    """Cancel your order and get a refund, up to 2 hours before the screening (FR7). The seats become free."""
    return OrderOut.from_order(await orders.refund(parse_object_id(order_id, "order"), user))


@router.post(
    "/admin/promo-codes", summary="Add a promo code",
    tags=["admin"],
    status_code=status.HTTP_201_CREATED,
    responses={**ADMIN_ERRORS, 409: {"model": ErrorResponse, "description": "The code exists (`promo_code_taken`)"}},
)
async def create_promo_code(body: PromoCodeIn, _: Admin, orders: Orders) -> PromoCodeOut:
    """Add a promo code: a discount for checkouts in a period, usable a limited number of times in total."""
    return PromoCodeOut.from_promo(await orders.create_promo_code(body.to_new()))


@router.get("/admin/promo-codes", summary="List promo codes", tags=["admin"], responses=ADMIN_ERRORS)
async def list_promo_codes(_: Admin, orders: Orders) -> list[PromoCodeOut]:
    """Promo codes with how many times each was used."""
    return [PromoCodeOut.from_promo(p) for p in await orders.list_promo_codes()]
