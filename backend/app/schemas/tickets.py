from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from app.domain.catalog import SeatType
from app.schemas.common import RequestModel, example
from app.services.ticket_service import ScannedTicket

TicketCode = Annotated[str, StringConstraints(strip_whitespace=True, pattern="^[A-Za-z0-9_-]{8,64}$")]


class ScanRequest(RequestModel):
    model_config = example({"code": "SY9teUO_MvV4-iHy0DfoJg"})

    code: TicketCode = Field(description="The content of the ticket's QR code")


class ScanOut(BaseModel):
    order_id: str
    screening_id: str
    seat: str
    seat_type: SeatType
    scanned_at: datetime

    @classmethod
    def from_scan(cls, scan: ScannedTicket) -> "ScanOut":
        assert scan.ticket.scanned_at is not None
        return cls(
            order_id=str(scan.order.id),
            screening_id=str(scan.order.screening_id),
            seat=scan.ticket.seat,
            seat_type=scan.ticket.seat_type,
            scanned_at=scan.ticket.scanned_at,
        )
