"""Step 6: checkout, orders, refunds and promo codes (FR6, FR7)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from bson import ObjectId

from tests.test_seats import customer, hold, show, states  # noqa: F401  (show is a fixture)


def buy(client, show: dict, seats: list[str], who: str = "ona", promo_code: str | None = None):
    body = {"screening_id": show["id"], "seats": seats}
    if promo_code is not None:
        body["promo_code"] = promo_code
    return client.post("/orders", json=body, headers=show[who])


def hold_and_buy(client, show: dict, seats: list[str], who: str = "ona", promo_code: str | None = None) -> dict:
    for seat in seats:
        assert hold(client, show, seat, who=who).status_code == 201
    res = buy(client, show, seats, who=who, promo_code=promo_code)
    assert res.status_code == 201, res.text
    return res.json()


def create_promo(client, show: dict, code: str = "WINTER10", **overrides) -> dict:
    now = datetime.now(UTC)
    body = {
        "code": code,
        "discount_percent": 10,
        "valid_from": (now - timedelta(days=1)).isoformat(),
        "valid_to": (now + timedelta(days=30)).isoformat(),
        "usage_limit": 1,
    } | overrides
    res = client.post("/admin/promo-codes", json=body, headers=show["admin"])
    assert res.status_code == 201, res.text
    return res.json()


def lose_hold_to(redis_client, show: dict, seat: str, user_id: str) -> None:
    """Pretend Redis lost track of a hold: write a hold for ``user_id`` straight into Redis."""
    redis_client.set(f"hold:{show['id']}:{seat}", user_id, ex=600)


def user_id(client, headers: dict) -> str:
    return client.get("/users/me", headers=headers).json()["id"]


def test_checkout_sells_the_held_seats(client, show, redis_client):
    order = hold_and_buy(client, show, ["A-1", "B-2"])

    assert order["status"] == "paid"
    assert order["total"] == "20.50"  # 8.50 standard + 12.00 vip
    assert [(t["seat"], t["seat_type"], t["price"]) for t in order["tickets"]] == [
        ("A-1", "standard", "8.50"),
        ("B-2", "vip", "12.00"),
    ]
    codes = [t["code"] for t in order["tickets"]]
    assert len(set(codes)) == 2 and all(len(c) >= 16 for c in codes)
    assert datetime.fromisoformat(order["refundable_until"]) == datetime.fromisoformat(order["screening_starts_at"]) - timedelta(hours=2)

    seat_states = states(client, show, "petras")
    assert seat_states["A-1"] == seat_states["B-2"] == "sold"
    assert redis_client.exists(f"hold:{show['id']}:A-1") == 0  # holds are gone after checkout

    assert [o["id"] for o in client.get("/orders", headers=show["ona"]).json()] == [order["id"]]
    assert client.get(f"/orders/{order['id']}", headers=show["ona"]).json() == order
    assert client.get("/orders", headers=show["petras"]).json() == []


def test_checkout_needs_your_own_holds(client, show):
    res = buy(client, show, ["A-1"])
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "seats_not_held"

    hold(client, show, "A-2", who="petras")
    res = buy(client, show, ["A-2"])
    assert res.status_code == 409
    assert res.json()["error"]["details"] == {"seats": ["A-2"]}


def test_sold_seat_cannot_be_held_or_bought_again(client, show, redis_client):
    hold_and_buy(client, show, ["A-1"])

    res = hold(client, show, "A-1", who="petras")
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "seat_sold"


def test_seat_is_never_sold_twice_even_if_redis_loses_the_hold(client, show, redis_client, mongo_db):
    hold_and_buy(client, show, ["A-1"])
    # Petras somehow holds A-1 and A-2: the Redis check passes, so MongoDB's unique index decides.
    petras = user_id(client, show["petras"])
    lose_hold_to(redis_client, show, "A-1", petras)
    hold(client, show, "A-2", who="petras")

    res = buy(client, show, ["A-2", "A-1"], who="petras")
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "seats_taken"
    assert res.json()["error"]["details"] == {"seats": ["A-1"]}
    # All or nothing: A-2 wasn't sold either.
    assert mongo_db.orders.count_documents({"tickets.seat": "A-2"}) == 0


def test_parallel_checkouts_of_one_seat_sell_it_once(client, show, mongo_db):
    hold(client, show, "C-5")

    def try_buy(_: int) -> int:
        return buy(client, show, ["C-5"]).status_code

    with ThreadPoolExecutor(max_workers=20) as pool:
        codes = list(pool.map(try_buy, range(20)))
    assert sorted(codes) == [201] + [409] * 19
    assert mongo_db.orders.count_documents({"screening_id": ObjectId(show["id"]), "status": "paid"}) == 1


def test_promo_code_gives_a_discount_until_used_up(client, show, mongo_db):
    create_promo(client, show, discount_percent=15, usage_limit=1)

    order = hold_and_buy(client, show, ["A-1", "B-2"], promo_code=" winter10 ")
    assert order["promo_code"] == "WINTER10"
    assert order["discount_percent"] == 15
    assert order["total"] == "17.43"  # 20.50 - 15 %, rounded to cents

    hold(client, show, "A-2", who="petras")
    res = buy(client, show, ["A-2"], who="petras", promo_code="WINTER10")
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "promo_code_used_up"
    assert mongo_db.promo_codes.find_one({"code": "WINTER10"})["used"] == 1
    assert states(client, show)["A-2"] == "held"  # nothing was bought


def test_parallel_checkouts_cannot_overuse_a_promo_code(client, show, mongo_db):
    create_promo(client, show, usage_limit=3)
    users = [customer(client, f"user{i}") for i in range(10)]
    for i, headers in enumerate(users):
        assert client.post(f"/screenings/{show['id']}/holds", json={"seat": f"C-{i + 1}"}, headers=headers).status_code == 201

    def try_buy(i: int) -> int:
        body = {"screening_id": show["id"], "seats": [f"C-{i + 1}"], "promo_code": "WINTER10"}
        return client.post("/orders", json=body, headers=users[i]).status_code

    with ThreadPoolExecutor(max_workers=10) as pool:
        codes = list(pool.map(try_buy, range(10)))
    assert sorted(codes) == [201] * 3 + [409] * 7
    assert mongo_db.promo_codes.find_one({"code": "WINTER10"})["used"] == 3


def test_promo_use_is_given_back_when_the_order_fails(client, show, redis_client, mongo_db):
    create_promo(client, show)
    hold_and_buy(client, show, ["A-1"])
    lose_hold_to(redis_client, show, "A-1", user_id(client, show["petras"]))

    res = buy(client, show, ["A-1"], who="petras", promo_code="WINTER10")
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "seats_taken"
    assert mongo_db.promo_codes.find_one({"code": "WINTER10"})["used"] == 0


def test_unknown_and_expired_promo_codes(client, show):
    now = datetime.now(UTC)
    create_promo(
        client,
        show,
        code="SUMMER",
        valid_from=(now - timedelta(days=60)).isoformat(),
        valid_to=(now - timedelta(days=30)).isoformat(),
    )
    hold(client, show, "A-1")

    res = buy(client, show, ["A-1"], promo_code="NOSUCH")
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "promo_code_not_found"
    res = buy(client, show, ["A-1"], promo_code="SUMMER")
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "promo_code_expired"
    assert buy(client, show, ["A-1"], promo_code="bad code!").status_code == 422


def test_refund_frees_the_seats_once(client, show):
    order = hold_and_buy(client, show, ["A-1", "A-2"])

    res = client.post(f"/orders/{order['id']}/refund", headers=show["ona"])
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "refunded"
    assert res.json()["refunded_at"] is not None
    assert states(client, show)["A-1"] == "free"

    again = client.post(f"/orders/{order['id']}/refund", headers=show["ona"])
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "already_refunded"

    hold_and_buy(client, show, ["A-1"], who="petras")  # the seat can be sold again


def test_parallel_refunds_refund_once(client, show):
    order = hold_and_buy(client, show, ["A-1"])

    def try_refund(_: int) -> int:
        return client.post(f"/orders/{order['id']}/refund", headers=show["ona"]).status_code

    with ThreadPoolExecutor(max_workers=10) as pool:
        codes = list(pool.map(try_refund, range(10)))
    assert sorted(codes) == [200] + [409] * 9


def test_no_refund_less_than_2_hours_before_the_screening(client, show, mongo_db):
    order = hold_and_buy(client, show, ["A-1"])
    # Move the screening (and the copy of its start in the order) to 90 minutes from now.
    soon = datetime.now(UTC) + timedelta(minutes=90)
    mongo_db.orders.update_one({"_id": ObjectId(order["id"])}, {"$set": {"screening_starts_at": soon}})

    res = client.post(f"/orders/{order['id']}/refund", headers=show["ona"])
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "refund_too_late"
    assert mongo_db.orders.find_one({"_id": ObjectId(order["id"])})["status"] == "paid"


def test_orders_are_private(client, show, admin):
    order = hold_and_buy(client, show, ["A-1"])

    assert client.get(f"/orders/{order['id']}", headers=show["petras"]).status_code == 404
    assert client.post(f"/orders/{order['id']}/refund", headers=show["petras"]).status_code == 404
    assert client.get(f"/orders/{order['id']}", headers=admin).status_code == 200  # admins can look
    assert client.get("/orders").status_code == 401
    assert client.get(f"/orders/{ObjectId()}", headers=show["ona"]).status_code == 404


def test_cancelling_a_screening_refunds_its_orders(client, show):
    first = hold_and_buy(client, show, ["A-1"])
    second = hold_and_buy(client, show, ["A-2"], who="petras")

    assert client.post(f"/admin/screenings/{show['id']}/cancel", headers=show["admin"]).status_code == 200
    assert client.get(f"/orders/{first['id']}", headers=show["ona"]).json()["status"] == "refunded"
    assert client.get(f"/orders/{second['id']}", headers=show["petras"]).json()["status"] == "refunded"


def test_checkout_input_is_validated(client, show):
    hold(client, show, "A-1")
    too_many = [f"C-{n}" for n in range(1, 10)]
    assert buy(client, show, too_many).status_code == 422
    assert buy(client, show, ["A-1", "A-1"]).status_code == 422
    assert buy(client, show, []).status_code == 422
    res = client.post("/orders", json={"screening_id": {"$ne": None}, "seats": ["A-1"]}, headers=show["ona"])
    assert res.status_code == 422
    res = client.post("/orders", json={"screening_id": show["id"], "seats": ["A-1"], "total": "0"}, headers=show["ona"])
    assert res.status_code == 422  # the client can't set the price


def test_only_admins_manage_promo_codes(client, show):
    now = datetime.now(UTC)
    body = {
        "code": "VIP50",
        "discount_percent": 50,
        "valid_from": now.isoformat(),
        "valid_to": (now + timedelta(days=1)).isoformat(),
        "usage_limit": 5,
    }
    assert client.post("/admin/promo-codes", json=body, headers=show["ona"]).status_code == 403
    assert client.post("/admin/promo-codes", json=body, headers=show["admin"]).status_code == 201
    assert client.post("/admin/promo-codes", json=body | {"code": "vip50"}, headers=show["admin"]).status_code == 409
    assert client.post("/admin/promo-codes", json=body | {"code": "X", "discount_percent": 0}, headers=show["admin"]).status_code == 422
    bad_period = body | {"code": "LATER", "valid_to": now.isoformat(), "valid_from": (now + timedelta(days=1)).isoformat()}
    assert client.post("/admin/promo-codes", json=bad_period, headers=show["admin"]).status_code == 422
    listed = client.get("/admin/promo-codes", headers=show["admin"]).json()
    assert [(p["code"], p["used"]) for p in listed] == [("VIP50", 0)]


def test_hall_seats_cannot_change_while_it_has_upcoming_screenings(client, show):
    hall = show["hall"]
    body = {"name": "Hall 1", "formats": hall["formats"], "layout": hall["layout"][:1], "version": hall["version"]}
    res = client.put(f"/admin/halls/{hall['id']}", json=body, headers=show["admin"])
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "hall_has_screenings"

    renamed = body | {"name": "Red hall", "layout": hall["layout"]}
    assert client.put(f"/admin/halls/{hall['id']}", json=renamed, headers=show["admin"]).status_code == 200
