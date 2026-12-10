import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from bson import ObjectId

from app.domain.errors import Conflict, NotFound, ValidationFailed
from app.domain.order import Order, OrderStatus, PromoCode
from app.domain.screening import ScreeningStatus
from app.domain.user import Role, User
from app.repositories.hall_repository import HallRepository
from app.repositories.hold_store import HoldStore
from app.repositories.order_repository import OrderRepository
from app.repositories.promo_code_repository import PromoCodeRepository
from app.repositories.screening_repository import ScreeningRepository
from app.services.event_recorder import EventRecorder
from app.services.seat_service import ensure_on_sale, ensure_seats_exist

log = logging.getLogger(__name__)


@dataclass
class NewPromoCode:
    code: str
    discount_percent: int
    valid_from: datetime
    valid_to: datetime
    usage_limit: int


class OrderService:
    """Checkout, orders, refunds and promo codes (FR6, FR7).

    No step here needs a multi-document transaction:

    - the order with all its tickets is one document, and the unique index on
      ``{screening_id, tickets.seat}`` lets only one paid order have a seat;
    - a promo code use is reserved with one conditional ``$inc`` and given back if the order fails;
    - a refund is one conditional update on the order.
    """

    def __init__(
        self,
        screenings: ScreeningRepository,
        halls: HallRepository,
        orders: OrderRepository,
        promo_codes: PromoCodeRepository,
        holds: HoldStore,
        events: EventRecorder | None = None,
    ) -> None:
        self.screenings = screenings
        self.halls = halls
        self.orders = orders
        self.promo_codes = promo_codes
        self.holds = holds
        self.events = events or EventRecorder.disabled()

    # Checkout

    async def checkout(self, user: User, screening_id: ObjectId, seats: list[str], promo_code: str | None) -> Order:
        """Buy seats the user holds. Payment is simulated: the order is paid as soon as it's saved."""
        now = datetime.now(UTC)
        screening = await self.screenings.get(screening_id)
        ensure_on_sale(screening, now)
        hall = await self.halls.get(screening.hall_id)
        ensure_seats_exist(hall, seats)

        holders = await self.holds.holders(screening.id, seats)
        not_held = [seat for seat in seats if holders.get(seat) != user.id]
        if not_held:
            raise Conflict(
                "Hold the seats before buying them; holds expire after 10 minutes",
                code="seats_not_held",
                details={"seats": not_held},
            )

        promo = await self._reserve_promo(promo_code, now) if promo_code else None
        hall_seats = hall.seats()
        order_saved = False
        try:
            order = Order.buy(
                user_id=user.id,
                screening=screening,
                seats={seat: hall_seats[seat] for seat in seats},
                promo=promo,
                now=now,
            )
            try:
                # The unique index decides: if any seat is already in a paid order, nothing is saved.
                # This holds even if a Redis hold was lost or two checkouts of one seat run at once.
                await self.orders.insert(order)
            except Conflict as exc:
                if exc.code == "seats_taken":
                    exc.details = {"seats": sorted(await self.orders.sold_seats(screening.id, seats))}
                raise
            order_saved = True
        finally:
            # `finally`, not `except Exception`: a client that disconnects cancels the request with
            # CancelledError, which `except Exception` doesn't catch, and the use would be lost.
            if promo is not None and not order_saved:
                await self._give_back_use(promo.code)
        await self.holds.release_all(screening.id, seats, user.id)

        # The order is saved and paid, so it's a purchase for analytics even if it's refunded right
        # below: every refund event then has a purchase event to cancel out, whoever refunds it.
        self.events.purchase(order, screening, hall, user)

        # An admin may have cancelled the screening between our check and the insert.
        # Cancelling refunds the screening's paid orders, so refund this one the same way.
        # The customer gets an error and keeps nothing, so the promo code use goes back too.
        if (await self.screenings.get(screening.id)).status is ScreeningStatus.CANCELLED:
            for refunded in await self.orders.refund_screening(screening.id, datetime.now(UTC)):
                self.events.refund(refunded)
            if promo is not None:
                await self._give_back_use(promo.code)
            raise Conflict("The screening was cancelled; the order was refunded", code="screening_cancelled")
        return order

    async def _give_back_use(self, code: str) -> None:
        """Give back a promo code use without hiding the error that made the checkout fail."""
        try:
            await self.promo_codes.give_back_use(code)
        except Exception:
            log.exception("Couldn't give back a use of promo code %s", code)

    async def _reserve_promo(self, code: str, now: datetime) -> PromoCode:
        promo = await self.promo_codes.reserve_use(code, now)
        if promo is not None:
            return promo
        # Nothing matched: find out why, only to give a useful error.
        current = await self.promo_codes.find_by_code(code)
        if current is None:
            raise NotFound("No such promo code", code="promo_code_not_found")
        if not current.is_valid_at(now):
            raise ValidationFailed(
                "The promo code isn't valid now",
                code="promo_code_expired",
                details={"valid_from": current.valid_from, "valid_to": current.valid_to},
            )
        raise Conflict("The promo code has been used up", code="promo_code_used_up")

    # Orders

    async def list_orders(self, user: User) -> list[Order]:
        return await self.orders.list_for_user(user.id)

    async def get_order(self, order_id: ObjectId, user: User) -> Order:
        """An order of the user. Staff and admins can see any order."""
        order = await self.orders.get(order_id)
        if order.user_id != user.id and not user.has_role(Role.STAFF, Role.ADMIN):
            raise self.orders.not_found()  # don't reveal that someone else's order exists
        return order

    async def refund(self, order_id: ObjectId, user: User) -> Order:
        now = datetime.now(UTC)
        refunded = await self.orders.refund(order_id, user.id, now)
        if refunded is not None:
            self.events.refund(refunded)
            return refunded
        current = await self.orders.find_by_id(order_id)
        if current is None or current.user_id != user.id:
            raise self.orders.not_found()
        if current.status is OrderStatus.REFUNDED:
            raise Conflict("The order is already refunded", code="already_refunded")
        raise Conflict(
            "Orders can be refunded only up to 2 hours before the screening",
            code="refund_too_late",
            details={"deadline": current.refund_deadline()},
        )

    # Promo codes (admin)

    async def create_promo_code(self, new: NewPromoCode) -> PromoCode:
        if new.valid_to <= new.valid_from:
            raise ValidationFailed("valid_to must be after valid_from", code="bad_period")
        promo = PromoCode(
            id=ObjectId(),
            code=new.code,
            discount_percent=new.discount_percent,
            valid_from=new.valid_from.astimezone(UTC),
            valid_to=new.valid_to.astimezone(UTC),
            usage_limit=new.usage_limit,
        )
        await self.promo_codes.insert(promo)
        return promo

    async def list_promo_codes(self) -> list[PromoCode]:
        return await self.promo_codes.list()
