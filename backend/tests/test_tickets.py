"""Step 7: ticket scanning at the entrance (FR8)."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from tests.conftest import login, register
from tests.test_orders import hold_and_buy
from tests.test_schedule import local
from tests.test_seats import create_screening, show  # noqa: F401  (show is a fixture)


@pytest.fixture
def staff(client, admin) -> dict:
    """Authorization header of a staff member."""
    user = register(client, email="staff@example.com", password="secret-password", name="Rasa")
    res = client.put(f"/admin/users/{user['id']}/role", json={"role": "staff"}, headers=admin)
    assert res.status_code == 200
    return login(client, "staff@example.com", "secret-password")


def scan(client, screening_id: str, code: str, headers: dict):
    return client.post(f"/staff/screenings/{screening_id}/scan", json={"code": code}, headers=headers)


def test_ticket_is_scanned_once(client, show, staff):
    order = hold_and_buy(client, show, ["A-1", "A-2"])
    code = order["tickets"][0]["code"]

    res = scan(client, show["id"], code, staff)
    assert res.status_code == 200, res.text
    assert res.json()["seat"] == "A-1"
    assert res.json()["order_id"] == order["id"]

    tickets = client.get(f"/orders/{order['id']}", headers=show["ona"]).json()["tickets"]
    assert tickets[0]["scanned_at"] == res.json()["scanned_at"]
    assert tickets[1]["scanned_at"] is None  # only the scanned ticket

    again = scan(client, show["id"], code, staff)
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "already_scanned"
    assert again.json()["error"]["details"]["seat"] == "A-1"

    assert scan(client, show["id"], order["tickets"][1]["code"], staff).status_code == 200


def test_ticket_for_another_screening_is_rejected(client, show, staff):
    order = hold_and_buy(client, show, ["A-1"])
    other = create_screening(client, show, local(4, 18))

    res = scan(client, other["id"], order["tickets"][0]["code"], staff)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "wrong_screening"
    assert res.json()["error"]["details"]["ticket_screening_id"] == show["id"]

    # The failed scan didn't use the ticket up.
    assert scan(client, show["id"], order["tickets"][0]["code"], staff).status_code == 200


def test_refunded_and_unknown_tickets_are_rejected(client, show, staff):
    order = hold_and_buy(client, show, ["A-1"])
    client.post(f"/orders/{order['id']}/refund", headers=show["ona"])

    res = scan(client, show["id"], order["tickets"][0]["code"], staff)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "ticket_refunded"

    res = scan(client, show["id"], "no-such-ticket-code", staff)
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "ticket_not_found"

    assert scan(client, "0123456789abcdef01234567", order["tickets"][0]["code"], staff).status_code == 404
    assert scan(client, show["id"], "bad code!", staff).status_code == 422


def test_parallel_scans_of_one_ticket_let_it_in_once(client, show, staff):
    code = hold_and_buy(client, show, ["A-1"])["tickets"][0]["code"]
    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(lambda _: scan(client, show["id"], code, staff).status_code, range(8)))
    assert sorted(codes) == [200] + [409] * 7


def test_only_staff_and_admins_scan(client, show):
    code = hold_and_buy(client, show, ["A-1"])["tickets"][0]["code"]
    assert scan(client, show["id"], code, {}).status_code == 401
    assert scan(client, show["id"], code, show["ona"]).status_code == 403
    assert scan(client, show["id"], code, show["admin"]).status_code == 200
