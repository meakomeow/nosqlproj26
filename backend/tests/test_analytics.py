"""Step 9: analytics events in ClickHouse and the admin reports (FR12)."""

import time
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock
from decimal import Decimal
from zoneinfo import ZoneInfo

from bson import ObjectId

from app.dependencies import get_events
from app.domain.event import Event, EventType
from app.main import app
from app.repositories.event_store import COLUMNS, _row
from app.services.event_recorder import EventRecorder
from tests.test_catalog import create_movie
from tests.test_orders import hold_and_buy
from tests.test_seats import hold, show  # noqa: F401  (show is a fixture)
from tests.test_tickets import open_doors

TZ = ZoneInfo("Europe/Vilnius")


def events(clickhouse, event_type: str, count: int = 1, timeout: float = 5) -> list[dict]:
    """Events of one type, waiting until at least ``count`` have been written."""
    deadline = time.monotonic() + timeout
    while True:
        clickhouse.command("SYSTEM FLUSH ASYNC INSERT QUEUE")
        rows = list(
            clickhouse.query(
                "SELECT * FROM events WHERE event_type = {t:String} ORDER BY event_time", parameters={"t": event_type}
            ).named_results()
        )
        if len(rows) >= count or time.monotonic() > deadline:
            return rows
        time.sleep(0.1)


def test_user_actions_are_recorded_as_events(client, show, clickhouse, mongo_db):
    client.get(f"/movies/{show['movie']['id']}/page", headers=show["ona"])
    order = hold_and_buy(client, show, ["A-1", "B-2"])
    assert client.post(f"/orders/{order['id']}/refund", headers=show["ona"]).status_code == 200
    second = hold_and_buy(client, show, ["A-3"])
    open_doors(mongo_db, second)
    scan = client.post(
        f"/staff/screenings/{show['id']}/scan", json={"code": second["tickets"][0]["code"]}, headers=show["admin"]
    )
    assert scan.status_code == 200, scan.text

    assert len(events(clickhouse, "registration", 2)) == 2  # ona and petras
    assert len(events(clickhouse, "login", 3)) >= 3

    [view] = events(clickhouse, "movie_view")
    assert view["movie_id"] == show["movie"]["id"]
    assert view["genres"] == ["sci-fi", "drama"]

    [scheduled] = events(clickhouse, "screening_scheduled")
    assert scheduled["screening_id"] == show["id"]
    assert scheduled["hall_capacity"] == 18

    assert len(events(clickhouse, "seat_hold", 3)) == 3

    purchases = events(clickhouse, "purchase", 2)
    first = next(p for p in purchases if p["order_id"] == order["id"])
    assert first["tickets"] == 2
    assert first["amount"] == Decimal("20.50")
    assert first["seat_types"] == ["standard", "vip"]
    assert first["genres"] == ["sci-fi", "drama"]
    assert first["cinema_id"] == show["cinema"]["id"]
    assert first["hall_capacity"] == 18
    assert first["user_birth_year"] == 2000

    [refund] = events(clickhouse, "refund")
    assert (refund["order_id"], refund["tickets"], refund["amount"]) == (order["id"], 2, Decimal("20.50"))
    assert refund["user_id"] == first["user_id"]

    [scanned] = events(clickhouse, "ticket_scan")
    assert scanned["order_id"] == second["id"]


def test_actions_still_work_when_clickhouse_is_down(client, show):
    async def broken_store():
        raise ConnectionError("ClickHouse is down")

    app.dependency_overrides[get_events] = lambda: EventRecorder(broken_store)
    try:
        order = hold_and_buy(client, show, ["A-1"])
        assert order["status"] == "paid"
    finally:
        app.dependency_overrides.pop(get_events)


# Reports over a small known set of events


def at(day: date, hour: int) -> datetime:
    return datetime.combine(day, clock(hour), tzinfo=TZ).astimezone(UTC)


def seed_events(client, show, clickhouse) -> dict:
    """Two screenings in one 100-seat hall, one cancelled screening, sales, holds, views and signups."""
    today = datetime.now(TZ).date()
    d1, d2 = today - timedelta(days=10), today - timedelta(days=3)
    m1 = show["movie"]["id"]
    m2 = create_movie(client, show["admin"], title="Laugh Out", genres=["comedy", "drama"])["id"]
    cinema, hall = show["cinema"]["id"], show["hall"]["id"]
    s1, s2, s3 = (str(ObjectId()) for _ in range(3))
    users = [str(ObjectId()) for _ in range(4)]
    on_s1 = {"movie_id": m1, "genres": ["drama"], "cinema_id": cinema, "hall_id": hall, "hall_capacity": 100,
             "screening_id": s1, "screening_starts_at": at(d1, 18)}
    on_s2 = on_s1 | {"movie_id": m2, "genres": ["comedy", "drama"], "screening_id": s2, "screening_starts_at": at(d2, 20)}
    on_s3 = on_s1 | {"screening_id": s3, "screening_starts_at": at(d2, 12)}

    def ev(event_type: EventType, when: datetime, **fields) -> Event:
        return Event(type=event_type, time=when, **fields)

    rows = [
        ev(EventType.SCREENING_SCHEDULED, at(d1, 9), **on_s1),
        ev(EventType.SCREENING_SCHEDULED, at(d1, 9), **on_s2),
        ev(EventType.SCREENING_SCHEDULED, at(d1, 9), **on_s3),
        ev(EventType.SCREENING_CANCELLED, at(d1, 10), **on_s3),
        ev(EventType.REGISTRATION, at(d1, 8), user_id=users[0]),
        ev(EventType.REGISTRATION, at(d1, 9), user_id=users[1]),
        ev(EventType.REGISTRATION, at(d2, 9), user_id=users[2]),
        *(ev(EventType.MOVIE_VIEW, at(d1, 11), movie_id=m1) for _ in range(3)),
        ev(EventType.MOVIE_VIEW, at(d2, 11), movie_id=m2),
        ev(EventType.SEAT_HOLD, at(d1, 12), user_id=users[0], **on_s1),
        ev(EventType.SEAT_HOLD, at(d1, 12), user_id=users[1], **on_s1),
        ev(EventType.SEAT_HOLD, at(d2, 12), user_id=users[2], **on_s2),
        ev(EventType.SEAT_HOLD, at(d2, 12), user_id=users[3], **on_s2),  # never bought
        ev(EventType.PURCHASE, at(d1, 13), user_id=users[0], user_birth_year=2000, order_id="o1", tickets=3,
           seat_types=["standard", "standard", "vip"], amount=Decimal("30.00"), **on_s1),
        ev(EventType.PURCHASE, at(d1, 13), user_id=users[1], user_birth_year=1980, order_id="o2", tickets=2,
           seat_types=["standard", "standard"], amount=Decimal("20.00"), **on_s1),
        ev(EventType.REFUND, at(d1, 14), user_id=users[1], order_id="o2", tickets=2,
           seat_types=["standard", "standard"], amount=Decimal("20.00"), **on_s1),
        ev(EventType.PURCHASE, at(d2, 13), user_id=users[2], user_birth_year=1960, order_id="o3", tickets=5,
           seat_types=["standard"] * 5, amount=Decimal("40.00"), **on_s2),
    ]
    clickhouse.insert("events", [_row(e) for e in rows], column_names=COLUMNS)
    return {"d1": d1, "d2": d2, "m1": m1, "m2": m2, "s1": s1, "s2": s2, "hall": hall,
            "range": {"from": (today - timedelta(days=20)).isoformat(), "to": (today - timedelta(days=1)).isoformat()}}


def report(client, show, name: str, **params) -> dict:
    res = client.get(f"/admin/reports/{name}", params=params, headers=show["admin"])
    assert res.status_code == 200, res.text
    return res.json()


def test_sales_report(client, show, clickhouse):
    known = seed_events(client, show, clickhouse)
    by_day = report(client, show, "sales", **known["range"])["rows"]
    assert [(r["period"], r["tickets"], r["revenue"]) for r in by_day] == [
        (known["d1"].isoformat(), 3, "30.00"),  # 3 + 2 sold, 2 refunded
        (known["d2"].isoformat(), 5, "40.00"),
    ]
    by_month = report(client, show, "sales", **known["range"], period="month", group_by="movie")["rows"]
    totals: dict[str, list[int]] = {}
    for r in by_month:
        totals.setdefault(r["name"], [0, 0])
        totals[r["name"]][0] += r["tickets"]
    assert totals == {"Dune: Part Two": [3, 0], "Laugh Out": [5, 0]}
    by_cinema = report(client, show, "sales", **known["range"], period="month", group_by="cinema")["rows"]
    assert {r["name"] for r in by_cinema} == {show["cinema"]["name"]}


def test_occupancy_report(client, show, clickhouse):
    known = seed_events(client, show, clickhouse)
    [hall] = report(client, show, "occupancy", **known["range"], by="hall")["rows"]
    # The cancelled screening is left out: 2 screenings x 100 seats, 8 seats sold.
    assert (hall["label"], hall["screenings"], hall["seats"], hall["sold"], hall["occupancy_percent"]) == (
        "Hall 1", 2, 200, 8, 4.0,
    )
    by_screening = report(client, show, "occupancy", **known["range"], by="screening")["rows"]
    assert [(r["key"], r["occupancy_percent"]) for r in by_screening] == [(known["s1"], 3.0), (known["s2"], 5.0)]
    by_hour = report(client, show, "occupancy", **known["range"], by="hour")["rows"]
    assert [r["label"] for r in by_hour] == ["18:00", "20:00"]
    by_weekday = report(client, show, "occupancy", **known["range"], by="weekday")["rows"]
    assert {r["label"] for r in by_weekday} == {known["d1"].strftime("%A"), known["d2"].strftime("%A")}


def test_popular_movies_and_genres(client, show, clickhouse):
    known = seed_events(client, show, clickhouse)
    body = report(client, show, "popular", **known["range"])
    assert [(m["title"], m["tickets"]) for m in body["movies"]] == [("Laugh Out", 5), ("Dune: Part Two", 3)]
    assert [(g["genre"], g["tickets"]) for g in body["genres"]] == [("drama", 8), ("comedy", 5)]


def test_conversion_funnel(client, show, clickhouse):
    known = seed_events(client, show, clickhouse)
    body = report(client, show, "funnel", **known["range"])
    assert (body["movie_views"], body["holds"], body["purchases"], body["holds_without_purchase"]) == (4, 4, 3, 1)
    assert body["abandoned_percent"] == 25.0
    one_movie = report(client, show, "funnel", **known["range"], movie_id=known["m2"])
    assert (one_movie["movie_views"], one_movie["holds"], one_movie["purchases"]) == (1, 2, 1)


def test_ticket_prices_and_seat_mix(client, show, clickhouse):
    known = seed_events(client, show, clickhouse)
    body = report(client, show, "ticket-prices", **known["range"])
    assert (body["orders"], body["tickets"], body["average_order_total"]) == (3, 10, "30.00")  # 90.00 in 3 orders
    assert [(s["seat_type"], s["tickets"], s["percent"]) for s in body["seat_types"]] == [
        ("standard", 9, 90.0),
        ("vip", 1, 10.0),
    ]


def test_audience_by_age_and_genre(client, show, clickhouse):
    known = seed_events(client, show, clickhouse)
    rows = report(client, show, "audience", **known["range"])["rows"]
    year = known["d1"].year

    def group(birth_year: int) -> str:
        age = year - birth_year
        bounds = [(18, "under 18"), (25, "18-24"), (35, "25-34"), (45, "35-44"), (55, "45-54")]
        return next((name for limit, name in bounds if age < limit), "55+")

    expected: dict[tuple[str, str], int] = {}
    for birth_year, genres, tickets in [(2000, ["drama"], 3), (1980, ["drama"], 2), (1960, ["comedy", "drama"], 5)]:
        for genre in genres:
            key = (group(birth_year), genre)
            expected[key] = expected.get(key, 0) + tickets
    assert {(r["age_group"], r["genre"]): r["tickets"] for r in rows} == expected


def test_registrations_by_period(client, show, clickhouse):
    known = seed_events(client, show, clickhouse)
    rows = report(client, show, "registrations", **known["range"])["rows"]
    assert [(r["period"], r["registrations"]) for r in rows] == [(known["d1"].isoformat(), 2), (known["d2"].isoformat(), 1)]


def test_reports_are_cached_and_admin_only(client, show, clickhouse):
    known = seed_events(client, show, clickhouse)
    first = client.get("/admin/reports/popular", params=known["range"], headers=show["admin"])
    again = client.get("/admin/reports/popular", params=known["range"], headers=show["admin"])
    assert (first.headers["X-Cache"], again.headers["X-Cache"]) == ("MISS", "HIT")
    assert again.json() == first.json()

    assert client.get("/admin/reports/popular", headers=show["ona"]).status_code == 403
    assert client.get("/admin/reports/sales", params={"period": "year"}, headers=show["admin"]).status_code == 422
    bad = client.get("/admin/reports/sales", params={"from": "2026-12-10", "to": "2026-12-01"}, headers=show["admin"])
    assert bad.status_code == 422
    assert client.get("/admin/reports/funnel", params={"movie_id": "x"}, headers=show["admin"]).status_code == 422
