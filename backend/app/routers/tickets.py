from fastapi import APIRouter

from app.dependencies import Staff, Tickets
from app.repositories.base import parse_object_id
from app.schemas.common import ErrorResponse
from app.schemas.tickets import ScanOut, ScanRequest

router = APIRouter(tags=["staff"])


@router.post(
    "/staff/screenings/{screening_id}/scan", summary="Scan a ticket at the entrance",
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse, "description": "Only staff and admins scan tickets"},
        404: {"model": ErrorResponse, "description": "No such screening or ticket"},
        409: {
            "model": ErrorResponse,
            "description": "Already scanned (`already_scanned`), for another screening (`wrong_screening`) "
            "or refunded (`ticket_refunded`)",
        },
    },
)
async def scan_ticket(screening_id: str, body: ScanRequest, _: Staff, tickets: Tickets) -> ScanOut:
    """Scan a ticket at the entrance of the screening you're checking (FR8).

    One conditional update marks the ticket scanned only if it belongs to this screening, its
    order is paid and it hasn't been scanned, so a ticket gets in once even if scanned twice at once.
    """
    scan = await tickets.scan(parse_object_id(screening_id, "screening"), body.code)
    return ScanOut.from_scan(scan)
