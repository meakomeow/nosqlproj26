from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from bson import ObjectId

from app.domain.catalog import Hall
from app.domain.errors import Conflict, ValidationFailed
from app.domain.order import MAX_TICKETS_PER_ORDER
from app.domain.screening import Screening, ScreeningStatus
from app.repositories.hall_repository import HallRepository
from app.repositories.hold_store import HoldStore
from app.repositories.order_repository import OrderRepository
from app.repositories.screening_repository import ScreeningRepository
from app.services.event_recorder import EventRecorder

# A user can hold at most as many seats of one screening as fit in one order.
MAX_HOLDS_PER_SCREENING = MAX_TICKETS_PER_ORDER


class SeatState(StrEnum):
    FREE = "free"
    HELD = "held"  # by someone else
    YOURS = "yours"  # held by the user asking
    SOLD = "sold"


@dataclass
class SeatMap:
    screening: Screening
    hall: Hall
    states: dict[str, SeatState]
    # Seconds left on each of the user's own holds.
    your_holds: dict[str, int]


def ensure_on_sale(screening: Screening, now: datetime) -> None:
    """Seats of a screening can be held and bought only while it's scheduled and hasn't started."""
    if screening.status is ScreeningStatus.CANCELLED:
        raise Conflict("The screening is cancelled", code="screening_cancelled")
    if screening.has_started(now):
        raise Conflict("The screening has already started", code="screening_started")


def ensure_seats_exist(hall: Hall, seats: list[str]) -> None:
    unknown = [seat for seat in seats if seat not in hall.seats()]
    if unknown:
        raise ValidationFailed("The hall has no such seats", code="unknown_seats", details={"seats": unknown})


class SeatService:
    """The seat map of a screening and seat holds (FR5).

    Sold seats come from paid orders in MongoDB, held seats from Redis. A hold only reserves
    the seat while the user chooses; it doesn't sell it (see ``OrderService.checkout``).
    """

    def __init__(
        self,
        screenings: ScreeningRepository,
        halls: HallRepository,
        orders: OrderRepository,
        holds: HoldStore,
        events: EventRecorder | None = None,
    ) -> None:
        self.screenings = screenings
        self.halls = halls
        self.orders = orders
        self.holds = holds
        self.events = events or EventRecorder.disabled()

    async def seat_map(self, screening_id: ObjectId, user_id: ObjectId | None) -> SeatMap:
        screening = await self.screenings.get(screening_id)
        hall = await self.halls.get(screening.hall_id)
        seats = list(hall.seats())
        sold = await self.orders.sold_seats(screening.id)
        holders = await self.holds.holders(screening.id, seats)
        states: dict[str, SeatState] = {}
        for seat in seats:
            if seat in sold:
                states[seat] = SeatState.SOLD
            elif seat not in holders:
                states[seat] = SeatState.FREE
            else:
                states[seat] = SeatState.YOURS if holders[seat] == user_id else SeatState.HELD
        yours = [seat for seat, state in states.items() if state is SeatState.YOURS]
        your_holds = {seat: await self.holds.ttl_of(screening.id, seat) for seat in yours}
        return SeatMap(screening=screening, hall=hall, states=states, your_holds=your_holds)

    async def hold(self, screening_id: ObjectId, seat: str, user_id: ObjectId) -> int:
        """Hold a seat for the user. Returns the seconds until the hold expires."""
        screening = await self.screenings.get(screening_id)
        ensure_on_sale(screening, datetime.now(UTC))
        hall = await self.halls.get(screening.hall_id)
        ensure_seats_exist(hall, [seat])
        if await self.orders.sold_seats(screening.id, [seat]):
            raise Conflict("This seat is already sold", code="seat_sold")

        holders = await self.holds.holders(screening.id, list(hall.seats()))
        others_of_user = [s for s, holder in holders.items() if holder == user_id and s != seat]
        # Two parallel requests of one user could both pass this check and end at 9 holds.
        # That's harmless: an order can't have more than 8 tickets anyway.
        if len(others_of_user) >= MAX_HOLDS_PER_SCREENING:
            raise Conflict(
                f"You can hold at most {MAX_HOLDS_PER_SCREENING} seats of a screening",
                code="too_many_holds",
                details={"held": sorted(others_of_user)},
            )
        if not await self.holds.take(screening.id, seat, user_id):
            raise Conflict("Someone else is holding this seat", code="seat_held")
        self.events.seat_hold(screening, hall, hall.seats()[seat].value, user_id)
        return await self.holds.ttl_of(screening.id, seat)

    async def release(self, screening_id: ObjectId, seat: str, user_id: ObjectId) -> None:
        await self.screenings.get(screening_id)  # 404 for an unknown screening
        if not await self.holds.release(screening_id, seat, user_id):
            raise Conflict("You aren't holding this seat", code="seat_not_held")
