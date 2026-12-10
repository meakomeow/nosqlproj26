"""Step 5: the seat map and seat holds (FR5)."""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from bson import ObjectId

from tests.conftest import login, register
from tests.test_catalog import LAYOUT, create_cinema, create_hall, create_movie
from tests.test_schedule import local, screening_body

# The test hall: the 8 seats of LAYOUT plus a row of 10 standard seats.
BIG_LAYOUT = [*LAYOUT, {"row": "C", "seats": [{"number": n, "type": "standard"} for n in range(1, 11)]}]


def customer(client, name: str) -> dict:
    """Register a customer and return their Authorization header."""
    email = f"{name}@example.com"
    register(client, email=email, password="secret-password", name=name.capitalize())
    return login(client, email, "secret-password")


def create_screening(client, catalog: dict, starts_at: datetime) -> dict:
    res = client.post("/admin/screenings", json=screening_body(catalog, starts_at), headers=catalog["admin"])
    assert res.status_code == 201, res.text
    return res.json()


@pytest.fixture
def show(client, admin) -> dict:
    """A screening in 3 days, the admin header and two logged-in customers."""
    cinema = create_cinema(client, admin)
    catalog = {
        "admin": admin,
        "cinema": cinema,
        "hall": create_hall(client, admin, cinema["id"], layout=BIG_LAYOUT),
        "movie": create_movie(client, admin),
    }
    screening = create_screening(client, catalog, local(3, 18))
    return {
        **catalog,
        "screening": screening,
        "id": screening["id"],
        "ona": customer(client, "ona"),
        "petras": customer(client, "petras"),
    }


def hold(client, show: dict, seat: str, who: str = "ona"):
    return client.post(f"/screenings/{show['id']}/holds", json={"seat": seat}, headers=show[who])


def release(client, show: dict, seat: str, who: str = "ona"):
    return client.delete(f"/screenings/{show['id']}/holds/{seat}", headers=show[who])


def states(client, show: dict, who: str | None = None) -> dict[str, str]:
    res = client.get(f"/screenings/{show['id']}/seats", headers=show[who] if who else None)
    assert res.status_code == 200, res.text
    return {seat["id"]: seat["state"] for row in res.json()["rows"] for seat in row["seats"]}


def test_seat_map_shows_the_hall_with_prices(client, show):
    res = client.get(f"/screenings/{show['id']}/seats")
    assert res.status_code == 200
    body = res.json()
    assert body["hall_name"] == "Hall 1"
    assert [row["row"] for row in body["rows"]] == ["A", "B", "C"]
    seats = {seat["id"]: seat for row in body["rows"] for seat in row["seats"]}
    assert len(seats) == 18
    assert {s["state"] for s in seats.values()} == {"free"}
    assert seats["A-1"]["price"] == "8.50"
    assert seats["B-2"] | {"state": None} == {"id": "B-2", "number": 2, "type": "vip", "price": "12.00", "state": None}
    assert seats["B-1"]["price"] == "6.00"
    assert body["your_holds"] == []


def test_holding_a_seat_shows_it_as_held_to_others(client, show, redis_client):
    res = hold(client, show, "A-3")
    assert res.status_code == 201, res.text
    assert res.json()["seat"] == "A-3"
    assert 590 <= res.json()["expires_in"] <= 600

    key = f"hold:{show['id']}:A-3"
    assert 0 < redis_client.ttl(key) <= 600
    assert states(client, show, "ona")["A-3"] == "yours"
    assert states(client, show, "petras")["A-3"] == "held"
    assert states(client, show)["A-3"] == "held"
    assert [h["seat"] for h in client.get(f"/screenings/{show['id']}/seats", headers=show["ona"]).json()["your_holds"]] == ["A-3"]


def test_second_user_cannot_hold_a_held_seat(client, show):
    assert hold(client, show, "A-3").status_code == 201

    res = hold(client, show, "A-3", who="petras")
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "seat_held"
    assert hold(client, show, "A-3").status_code == 201  # holding your own seat again is fine


def test_parallel_holds_of_one_seat_give_it_to_one_user(client, show):
    headers = [customer(client, f"user{i}") for i in range(15)]

    def try_hold(h: dict) -> int:
        return client.post(f"/screenings/{show['id']}/holds", json={"seat": "C-5"}, headers=h).status_code

    with ThreadPoolExecutor(max_workers=15) as pool:
        codes = list(pool.map(try_hold, headers))
    assert sorted(codes) == [201] + [409] * 14


def test_only_the_holder_can_release_a_seat(client, show):
    hold(client, show, "A-3")

    res = release(client, show, "A-3", who="petras")
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "seat_not_held"
    assert states(client, show)["A-3"] == "held"

    assert release(client, show, "A-3").status_code == 204
    assert states(client, show)["A-3"] == "free"
    assert hold(client, show, "A-3", who="petras").status_code == 201


def test_hold_disappears_after_its_ttl(client, show, redis_client):
    hold(client, show, "A-3")
    # Let the hold run out now instead of waiting 10 minutes.
    redis_client.pexpire(f"hold:{show['id']}:A-3", 1)
    time.sleep(0.05)

    assert states(client, show)["A-3"] == "free"
    assert hold(client, show, "A-3", who="petras").status_code == 201


def test_a_user_holds_at_most_8_seats_of_a_screening(client, show):
    for n in range(1, 9):
        assert hold(client, show, f"C-{n}").status_code == 201

    res = hold(client, show, "C-9")
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "too_many_holds"
    assert hold(client, show, "C-1").status_code == 201  # renewing a hold doesn't count as a new one
    assert hold(client, show, "C-9", who="petras").status_code == 201


def test_hold_needs_a_real_seat_and_a_session(client, show):
    res = hold(client, show, "Z-99")
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "unknown_seats"
    assert hold(client, show, "seven").status_code == 422  # not a seat id at all
    assert client.post(f"/screenings/{show['id']}/holds", json={"seat": {"$ne": None}}, headers=show["ona"]).status_code == 422
    assert client.post(f"/screenings/{show['id']}/holds", json={"seat": "A-1"}).status_code == 401
    assert client.post(f"/screenings/{ObjectId()}/holds", json={"seat": "A-1"}, headers=show["ona"]).status_code == 404


def test_no_holds_on_a_cancelled_or_started_screening(client, show, mongo_db):
    other = create_screening(client, show, local(3, 22))
    client.post(f"/admin/screenings/{other['id']}/cancel", headers=show["admin"])
    res = client.post(f"/screenings/{other['id']}/holds", json={"seat": "A-1"}, headers=show["ona"])
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "screening_cancelled"

    mongo_db.screenings.update_one(
        {"_id": ObjectId(show["id"])}, {"$set": {"starts_at": datetime.now(UTC) - timedelta(minutes=5)}}
    )
    res = hold(client, show, "A-1")
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "screening_started"
