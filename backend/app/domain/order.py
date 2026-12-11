"""Orders, tickets and promo codes (FR6, FR7).

An order holds all its tickets, so one insert either sells every seat of the order or none:
the unique index on ``{screening_id, tickets.seat}`` (partial on paid orders) rejects the whole
document if any of its seats is already sold.
"""

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from bson import ObjectId

from app.domain.catalog import SeatType
from app.domain.errors import ValidationFailed
from app.domain.screening import Screening

MAX_TICKETS_PER_ORDER = 8
# Refunds are allowed until this long before the screening starts, and tickets can be scanned
# only from then on, so a ticket that was let in can never be refunded.
REFUND_DEADLINE = timedelta(hours=2)
CENT = Decimal("0.01")


class OrderStatus(StrEnum):
    PAID = "paid"
    REFUNDED = "refunded"


def new_ticket_code() -> str:
    """A random code for the ticket's QR code. Unique by an index, and too long to guess."""
    return secrets.token_urlsafe(16)


@dataclass
class Ticket:
    code: str
    seat: str
    seat_type: SeatType
    price: Decimal
    scanned_at: datetime | None = None


@dataclass
class PromoCode:
    id: ObjectId
    code: str
    discount_percent: int
    valid_from: datetime
    valid_to: datetime
    usage_limit: int
    used: int = 0

    def is_valid_at(self, moment: datetime) -> bool:
        return self.valid_from <= moment <= self.valid_to


def to_millis(moment: datetime) -> datetime:
    """``moment`` cut to whole milliseconds, the precision MongoDB stores."""
    return moment.replace(microsecond=moment.microsecond // 1000 * 1000)


def apply_discount(subtotal: Decimal, discount_percent: int) -> Decimal:
    """``subtotal`` minus ``discount_percent`` %, rounded to cents."""
    return (subtotal * (100 - discount_percent) / 100).quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class Order:
    id: ObjectId
    user_id: ObjectId
    screening_id: ObjectId
    # Copied from the screening (whose start never changes), so a refund can check the
    # 2-hour deadline in the same single-document update that refunds the order.
    screening_starts_at: datetime
    tickets: list[Ticket]
    total: Decimal
    status: OrderStatus
    created_at: datetime
    promo_code: str | None = None
    discount_percent: int = 0
    refunded_at: datetime | None = None

    @property
    def seats(self) -> list[str]:
        return [t.seat for t in self.tickets]

    @classmethod
    def buy(
        cls,
        *,
        user_id: ObjectId,
        screening: Screening,
        seats: dict[str, SeatType],
        promo: PromoCode | None,
        now: datetime,
    ) -> "Order":
        """A paid order for ``seats`` (seat id to seat type) at the screening's prices."""
        if not 1 <= len(seats) <= MAX_TICKETS_PER_ORDER:
            raise ValidationFailed(
                f"An order has 1 to {MAX_TICKETS_PER_ORDER} tickets", code="wrong_ticket_count"
            )
        tickets = [
            Ticket(code=new_ticket_code(), seat=seat, seat_type=seat_type, price=screening.prices[seat_type])
            for seat, seat_type in seats.items()
        ]
        discount = promo.discount_percent if promo else 0
        return cls(
            id=ObjectId(),
            user_id=user_id,
            screening_id=screening.id,
            screening_starts_at=screening.starts_at,
            tickets=tickets,
            total=apply_discount(sum((t.price for t in tickets), Decimal("0")), discount),
            status=OrderStatus.PAID,
            created_at=to_millis(now),
            promo_code=promo.code if promo else None,
            discount_percent=discount,
        )

    def ticket(self, code: str) -> Ticket:
        return next(t for t in self.tickets if t.code == code)

    def refund_deadline(self) -> datetime:
        """When refunds close and scanning opens."""
        return self.screening_starts_at - REFUND_DEADLINE
