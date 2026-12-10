"""Fixes from the review of PR #4: promo code uses are never lost, and a hall's seats can't
change under a screening that is being added.

The checkout races are hard to time through the API, so those tests run OrderService with
stand-in repositories that fail at exactly the step the race would hit.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId

from app.domain.catalog import Format, Hall, Row, Seat, SeatType
from app.domain.errors import Conflict
from app.domain.order import PromoCode
from app.domain.screening import Screening, ScreeningStatus
from app.domain.user import Role, User
from app.repositories.screening_repository import ScreeningRepository
from app.services.order_service import OrderService
from tests.test_catalog import create_cinema, create_hall

NOW = datetime.now(UTC)


def checkout_setup() -> dict:
    """An OrderService whose repositories are mocks, set up for a user who holds seat A-1."""
    hall = Hall(
        id=ObjectId(),
        cinema_id=ObjectId(),
        name="Hall 1",
        formats=[Format.TWO_D],
        layout=[Row(row="A", seats=[Seat(number=1, type=SeatType.STANDARD)])],
    )
    starts_at = (NOW + timedelta(days=1)).replace(minute=0, second=0, microsecond=0)
    screening = Screening(
        id=ObjectId(),
        movie_id=ObjectId(),
        hall_id=hall.id,
        cinema_id=hall.cinema_id,
        starts_at=starts_at,
        ends_at=starts_at + timedelta(hours=2),
        format=Format.TWO_D,
        language="en",
        subtitles=None,
        prices={t: Decimal("8.50") for t in SeatType},
        status=ScreeningStatus.SCHEDULED,
        slots=[starts_at],
    )
    user = User(
        id=ObjectId(), name="Ona", surname="Onaite", birth_year=1998, email="ona@example.com",
        password_hash="x", role=Role.CUSTOMER, created_at=NOW,
    )
    promo = PromoCode(
        id=ObjectId(), code="WINTER10", discount_percent=10, valid_from=NOW - timedelta(days=1),
        valid_to=NOW + timedelta(days=1), usage_limit=1, used=1,
    )
    mocks = {name: AsyncMock() for name in ("screenings", "halls", "orders", "promo_codes", "holds")}
    mocks["screenings"].get.return_value = screening
    mocks["halls"].get.return_value = hall
    mocks["holds"].holders.return_value = {"A-1": user.id}
    mocks["promo_codes"].reserve_use.return_value = promo
    mocks["orders"].sold_seats.return_value = {"A-1"}
    service = OrderService(**mocks)
    return {**mocks, "service": service, "user": user, "screening": screening}


def run_checkout(setup: dict):
    return asyncio.run(setup["service"].checkout(setup["user"], setup["screening"].id, ["A-1"], "WINTER10"))


def test_promo_use_is_given_back_when_the_screening_is_cancelled_during_checkout():
    setup = checkout_setup()
    cancelled = Screening(**{**setup["screening"].__dict__, "status": ScreeningStatus.CANCELLED})
    # The first read sees a scheduled screening; the check after the insert sees it cancelled.
    setup["screenings"].get.side_effect = [setup["screening"], cancelled]

    with pytest.raises(Conflict) as exc:
        run_checkout(setup)
    assert exc.value.code == "screening_cancelled"
    setup["orders"].refund_screening.assert_awaited_once()
    setup["promo_codes"].give_back_use.assert_awaited_once_with("WINTER10")


def test_promo_use_is_given_back_when_the_checkout_is_cancelled():
    # A client that disconnects cancels the request with CancelledError while the insert runs.
    setup = checkout_setup()
    setup["orders"].insert.side_effect = asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        run_checkout(setup)
    setup["promo_codes"].give_back_use.assert_awaited_once_with("WINTER10")


def test_a_failing_give_back_keeps_the_original_error():
    setup = checkout_setup()
    setup["orders"].insert.side_effect = Conflict("Some of these seats are already sold", code="seats_taken")
    setup["promo_codes"].give_back_use.side_effect = RuntimeError("MongoDB went away")

    with pytest.raises(Conflict) as exc:
        run_checkout(setup)
    assert exc.value.code == "seats_taken"
    assert exc.value.details == {"seats": ["A-1"]}


def test_promo_use_is_kept_when_the_order_is_saved():
    setup = checkout_setup()
    order = run_checkout(setup)
    assert order.promo_code == "WINTER10"
    setup["promo_codes"].give_back_use.assert_not_awaited()


def test_hall_seats_cannot_change_if_a_screening_is_added_during_the_change(client, admin, mongo_db, monkeypatch):
    cinema = create_cinema(client, admin)
    hall = create_hall(client, admin, cinema["id"])
    smaller = {"name": hall["name"], "formats": hall["formats"], "layout": hall["layout"][:1], "version": 1}

    # A screening is added right after the "no upcoming screenings" check: creating a screening
    # first bumps the hall's counter, which is what this stand-in does.
    check = ScreeningRepository.exists

    async def exists_then_screening_added(self, query):
        found = await check(self, query)
        mongo_db.halls.update_one({"_id": ObjectId(hall["id"])}, {"$inc": {"screenings_added": 1}})
        return found

    monkeypatch.setattr(ScreeningRepository, "exists", exists_then_screening_added)
    res = client.put(f"/admin/halls/{hall['id']}", json=smaller, headers=admin)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "hall_has_screenings"
    assert client.get(f"/halls/{hall['id']}").json()["seat_count"] == hall["seat_count"]

    # Without a screening arriving, the same change goes through.
    monkeypatch.undo()
    res = client.put(f"/admin/halls/{hall['id']}", json=smaller, headers=admin)
    assert res.status_code == 200, res.text
    assert res.json()["seat_count"] == len(hall["layout"][0]["seats"])
