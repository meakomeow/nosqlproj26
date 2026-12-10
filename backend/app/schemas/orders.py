from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, BeforeValidator, Field, StringConstraints, field_validator

from app.db.collections import SEAT_ID_PATTERN
from app.domain.catalog import SeatType, seat_id
from app.domain.order import MAX_TICKETS_PER_ORDER, Order, OrderStatus, PromoCode, Ticket
from app.schemas.common import ObjectIdStr, RequestModel, example
from app.services.order_service import NewPromoCode
from app.services.seat_service import SeatMap, SeatState

SeatId = Annotated[str, StringConstraints(pattern=SEAT_ID_PATTERN), Field(examples=["A-3"])]
# Promo codes are stored in upper case; requests may use any case.
PromoCodeStr = Annotated[
    str,
    BeforeValidator(lambda v: v.strip().upper() if isinstance(v, str) else v),
    StringConstraints(pattern="^[A-Z0-9]{3,20}$"),
]


# Seat map and holds (FR5)


class HoldRequest(RequestModel):
    model_config = example({"seat": "A-3"})

    seat: SeatId


class HoldOut(BaseModel):
    seat: str
    expires_in: int = Field(description="Seconds until the hold expires and the seat is free again")


class SeatOut(BaseModel):
    id: str
    number: int
    type: SeatType
    price: Decimal
    state: SeatState = Field(description="`yours` means you hold it; `held` means someone else does")


class SeatRowOut(BaseModel):
    row: str
    seats: list[SeatOut]


class SeatMapOut(BaseModel):
    screening_id: str
    hall_id: str
    hall_name: str
    starts_at: datetime
    rows: list[SeatRowOut]
    your_holds: list[HoldOut]

    @classmethod
    def from_map(cls, seat_map: SeatMap) -> "SeatMapOut":
        s, hall = seat_map.screening, seat_map.hall
        rows = []
        for row in hall.layout:
            seats = []
            for seat in row.seats:
                sid = seat_id(row.row, seat.number)
                seats.append(
                    SeatOut(id=sid, number=seat.number, type=seat.type, price=s.prices[seat.type], state=seat_map.states[sid])
                )
            rows.append(SeatRowOut(row=row.row, seats=seats))
        return cls(
            screening_id=str(s.id),
            hall_id=str(hall.id),
            hall_name=hall.name,
            starts_at=s.starts_at,
            rows=rows,
            your_holds=[HoldOut(seat=seat, expires_in=ttl) for seat, ttl in sorted(seat_map.your_holds.items())],
        )


# Checkout and orders (FR6, FR7)


class CheckoutRequest(RequestModel):
    model_config = example({"screening_id": "6759a1f04c1e2b3a4d5e6f70", "seats": ["A-3", "A-4"], "promo_code": "WELCOME10"})

    screening_id: ObjectIdStr
    seats: list[SeatId] = Field(
        min_length=1, max_length=MAX_TICKETS_PER_ORDER, description="Seats you hold, 1 to 8", examples=[["A-3", "A-4"]]
    )
    promo_code: PromoCodeStr | None = Field(default=None, examples=["WELCOME10"])

    @field_validator("seats")
    @classmethod
    def no_repeats(cls, seats: list[str]) -> list[str]:
        if len(set(seats)) != len(seats):
            raise ValueError("each seat can be listed once")
        return seats


class TicketOut(BaseModel):
    code: str = Field(description="The content of the ticket's QR code")
    seat: str
    seat_type: SeatType
    price: Decimal
    scanned_at: datetime | None

    @classmethod
    def from_ticket(cls, t: Ticket) -> "TicketOut":
        return cls(code=t.code, seat=t.seat, seat_type=t.seat_type, price=t.price, scanned_at=t.scanned_at)


class OrderOut(BaseModel):
    id: str
    screening_id: str
    screening_starts_at: datetime
    status: OrderStatus
    tickets: list[TicketOut]
    promo_code: str | None
    discount_percent: int
    total: Decimal
    created_at: datetime
    refunded_at: datetime | None
    refundable_until: datetime

    @classmethod
    def from_order(cls, o: Order) -> "OrderOut":
        return cls(
            id=str(o.id),
            screening_id=str(o.screening_id),
            screening_starts_at=o.screening_starts_at,
            status=o.status,
            tickets=[TicketOut.from_ticket(t) for t in o.tickets],
            promo_code=o.promo_code,
            discount_percent=o.discount_percent,
            total=o.total,
            created_at=o.created_at,
            refunded_at=o.refunded_at,
            refundable_until=o.refund_deadline(),
        )


# Promo codes (admin)


class PromoCodeIn(RequestModel):
    model_config = example(
        {
            "code": "SPRING15",
            "discount_percent": 15,
            "valid_from": "2027-03-01T00:00:00+02:00",
            "valid_to": "2027-05-31T23:59:59+03:00",
            "usage_limit": 500,
        }
    )

    code: PromoCodeStr = Field(examples=["WINTER10"])
    discount_percent: int = Field(ge=1, le=100, examples=[10])
    valid_from: AwareDatetime = Field(examples=["2026-12-01T00:00:00+02:00"])
    valid_to: AwareDatetime = Field(examples=["2027-01-01T00:00:00+02:00"])
    usage_limit: int = Field(ge=1, le=1_000_000, examples=[100])

    def to_new(self) -> NewPromoCode:
        return NewPromoCode(**self.model_dump())


class PromoCodeOut(BaseModel):
    id: str
    code: str
    discount_percent: int
    valid_from: datetime
    valid_to: datetime
    usage_limit: int
    used: int

    @classmethod
    def from_promo(cls, p: PromoCode) -> "PromoCodeOut":
        return cls(
            id=str(p.id),
            code=p.code,
            discount_percent=p.discount_percent,
            valid_from=p.valid_from,
            valid_to=p.valid_to,
            usage_limit=p.usage_limit,
            used=p.used,
        )
