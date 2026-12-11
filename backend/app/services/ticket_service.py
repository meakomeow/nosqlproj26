from dataclasses import dataclass
from datetime import UTC, datetime

from bson import ObjectId

from app.domain.errors import Conflict, DomainError, NotFound
from app.domain.order import Order, OrderStatus, Ticket, to_millis
from app.domain.screening import Screening
from app.repositories.order_repository import OrderRepository
from app.repositories.screening_repository import ScreeningRepository
from app.services.event_recorder import EventRecorder


@dataclass
class ScannedTicket:
    order: Order
    ticket: Ticket


class TicketService:
    """Ticket scanning at the entrance (FR8)."""

    def __init__(
        self, orders: OrderRepository, screenings: ScreeningRepository, events: EventRecorder | None = None
    ) -> None:
        self.orders = orders
        self.screenings = screenings
        self.events = events or EventRecorder.disabled()

    async def scan(self, screening_id: ObjectId, code: str) -> ScannedTicket:
        """Let a ticket in to the screening the staff member is checking, once."""
        screening = await self.screenings.get(screening_id)
        order = await self.orders.scan_ticket(code, screening.id, to_millis(datetime.now(UTC)))
        if order is None:
            raise await self._why_not_scanned(code, screening)
        self.events.ticket_scan(order, screening)
        return ScannedTicket(order=order, ticket=order.ticket(code))

    async def _why_not_scanned(self, code: str, screening: Screening) -> DomainError:
        """The scan update matched nothing: find out why, only to give staff a useful error."""
        order = await self.orders.find_by_ticket_code(code)
        if order is None:
            return NotFound("No ticket has this code", code="ticket_not_found")
        ticket = order.ticket(code)
        if order.screening_id != screening.id:
            return Conflict(
                "This ticket is for another screening",
                code="wrong_screening",
                details={"ticket_screening_id": str(order.screening_id), "starts_at": order.screening_starts_at},
            )
        if order.status is OrderStatus.REFUNDED:
            return Conflict("This ticket was refunded", code="ticket_refunded")
        if ticket.scanned_at is None:
            return Conflict(
                "Tickets can be scanned only from 2 hours before the screening",
                code="scan_too_early",
                details={"opens_at": order.refund_deadline()},
            )
        return Conflict(
            "This ticket has already been scanned",
            code="already_scanned",
            details={"seat": ticket.seat, "scanned_at": ticket.scanned_at},
        )
