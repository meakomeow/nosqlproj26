"""Fixes from the review of PR #6: analytics never break public pages or startup, reports
answer 503 when ClickHouse is down, refunds are counted once, and seeding never crashes."""

import asyncio
import time
from collections import Counter
from datetime import UTC, datetime
from concurrent.futures import ThreadPoolExecutor

from clickhouse_connect.driver.exceptions import OperationalError
from fastapi.testclient import TestClient

import app.main
from app.db.clients import Databases
from app.main import app as api
from app.repositories.event_store import EventStore
from scripts.seed import main as seed
from tests.test_analytics import events
from tests.test_orders import hold_and_buy
from tests.test_seats import show  # noqa: F401  (a fixture)

EXPIRED = {"Authorization": "Bearer a-session-that-expired"}


def test_public_pages_ignore_an_expired_session(client, show):
    assert client.get("/schedule", headers=EXPIRED).status_code == 200
    assert client.get(f"/movies/{show['movie']['id']}/page", headers=EXPIRED).status_code == 200
    assert client.get("/users/me", headers=EXPIRED).status_code == 401  # private pages still refuse it


def test_reports_answer_503_when_clickhouse_is_unreachable(client, show, monkeypatch):
    async def unreachable(self):
        raise OperationalError("Error HTTPConnectionPool(host='clickhouse', port=8123): connection refused")

    monkeypatch.setattr(Databases, "clickhouse", unreachable)
    res = client.get("/admin/reports/sales", headers=show["admin"])
    assert res.status_code == 503
    assert res.json()["error"]["code"] == "analytics_unavailable"


def test_reports_answer_503_when_clickhouse_stops_answering(client, show, monkeypatch):
    async def timed_out(self, sql, parameters):
        raise OperationalError("Error HTTPConnectionPool(host='clickhouse', port=8123): Read timed out")

    monkeypatch.setattr(EventStore, "rows", timed_out)
    res = client.get("/admin/reports/occupancy", headers=show["admin"])
    assert res.status_code == 503
    assert res.json()["error"]["code"] == "analytics_unavailable"


def test_each_refund_is_counted_once_when_a_cancel_races_customer_refunds(client, show, clickhouse):
    orders = [hold_and_buy(client, show, [seat]) for seat in ("A-1", "A-2", "A-3", "A-4", "A-5")]

    def cancel():
        return client.post(f"/admin/screenings/{show['id']}/cancel", headers=show["admin"]).status_code

    def refund(order):
        return client.post(f"/orders/{order['id']}/refund", headers=show["ona"]).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        cancelled = pool.submit(cancel)
        list(pool.map(refund, orders))
    assert cancelled.result() == 200

    events(clickhouse, "refund", count=len(orders))
    time.sleep(0.5)  # give a duplicate, if any, time to arrive
    refunds = Counter(e["order_id"] for e in events(clickhouse, "refund", count=len(orders)))
    assert refunds == Counter({o["id"]: 1 for o in orders})


def test_startup_does_not_wait_for_clickhouse(monkeypatch):
    async def stuck_clickhouse(settings):
        await asyncio.sleep(60)  # accepts the connection, never answers

    monkeypatch.setattr(app.main, "init_clickhouse", stuck_clickhouse)
    started = time.monotonic()
    with TestClient(api) as test_client:
        assert time.monotonic() - started < 5
        assert test_client.get("/movies").status_code == 200


def test_seed_works_without_past_or_upcoming_days(client, mongo_db):
    asyncio.run(seed(reset=True, users=5, days_back=0, days_ahead=0))
    assert mongo_db.users.count_documents({"email": "customer@example.com"}) == 1


def test_seeded_reviews_are_not_dated_in_the_future(client, mongo_db):
    """Films that ended in the last two days got reviews up to 48 hours later, some after "now"."""
    asyncio.run(seed(reset=True, users=40, days_back=3, days_ahead=1, sales=1))
    finished = datetime.now(UTC)
    assert mongo_db.reviews.count_documents({}) > 0
    assert mongo_db.reviews.count_documents({"created_at": {"$gt": finished}}) == 0
