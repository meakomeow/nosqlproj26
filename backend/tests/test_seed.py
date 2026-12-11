"""Step 10: the seed script fills an empty database so that every report has data."""

import asyncio

from scripts.seed import main as seed
from tests.conftest import login

REPORTS = ["sales", "occupancy", "popular", "funnel", "ticket-prices", "audience", "registrations"]


def test_seed_fills_every_report(client, mongo_db):
    # A small seed into the test databases (conftest points the settings at them).
    asyncio.run(seed(reset=True, users=30, days_back=7, days_ahead=2, sales=1))

    assert mongo_db.cinemas.count_documents({}) == 3
    assert mongo_db.halls.count_documents({}) == 8
    assert mongo_db.movies.count_documents({}) == 30
    assert mongo_db.orders.count_documents({}) > 100
    assert mongo_db.reviews.count_documents({}) > 0

    admin = login(client, "admin@example.org", "admin-password")
    for name in REPORTS:
        res = client.get(f"/admin/reports/{name}", headers=admin)
        assert res.status_code == 200, res.text
        body = res.json()
        if name == "funnel":
            assert body["movie_views"] > 0 and body["purchases"] > 0
        elif name == "ticket-prices":
            assert body["tickets"] > 0
        elif name == "popular":
            assert body["movies"] and body["genres"]
        else:
            assert body["rows"], name

    customer = login(client, "customer@example.com", "demo12345")
    orders = client.get("/orders", headers=customer).json()
    assert len(orders) == 2
    assert any(t["scanned_at"] for o in orders for t in o["tickets"])  # can review the film it saw
    assert client.get("/users/me", headers=login(client, "staff@example.com", "demo12345")).json()["role"] == "staff"

    # The seeded movies are searchable (the seed rebuilds the Elasticsearch index).
    title = mongo_db.movies.find_one()["title"]
    res = client.get("/movies/search", params={"q": title})
    assert res.status_code == 200, res.text
    assert res.json()[0]["title"] == title
