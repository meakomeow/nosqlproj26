"""Race test for the demo: many users try to get the same seat at the same moment.

Run it against the running API:

    docker compose exec backend python scripts/race_test.py

It creates a fresh cinema, hall, movie and screening, then runs two rounds:

1. N users hold the same seat at once. Redis SET NX gives it to exactly one.
2. That user sends N checkouts of the seat at once (a double-click storm). All of them pass the
   hold check, so MongoDB decides: the unique index on {screening_id, tickets.seat} lets
   exactly one order be saved, and the others get 409 seats_taken. Requests that arrive
   after the order is saved find the hold already gone (seats_not_held).

3. N paid orders for seat A-2 are inserted straight into MongoDB at once, skipping the API and
   Redis entirely, as if the application had a bug. The unique index accepts exactly one.
"""

import argparse
import asyncio
import os
import secrets
from collections import Counter
from datetime import UTC, datetime, timedelta

import httpx
from bson import Decimal128, ObjectId
from pymongo import AsyncMongoClient
from pymongo.errors import DuplicateKeyError

API_URL = os.environ.get("API_URL", "http://localhost:8000")
ADMIN_EMAIL = os.environ.get("DEV_ADMIN_EMAIL", "admin@example.com")
ADMIN_PASSWORD = os.environ.get("DEV_ADMIN_PASSWORD", "admin12345")
MONGO_URL = os.environ.get("MONGO_URL", "mongodb://localhost:27017")
MONGO_DB = os.environ.get("MONGO_DB", "cinema")
PASSWORD = "race-test-password"


def check(res: httpx.Response, expected: int = 200) -> dict:
    if res.status_code != expected:
        raise SystemExit(f"{res.request.method} {res.request.url} -> {res.status_code}: {res.text}")
    return res.json() if res.content else {}


async def login(api: httpx.AsyncClient, email: str, password: str) -> dict:
    token = check(await api.post("/auth/login", json={"email": email, "password": password}))["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def new_user(api: httpx.AsyncClient, run: str, n: int) -> tuple[str, dict]:
    email = f"race-{run}-{n}@example.com"
    body = {"name": "Racer", "surname": f"No{n}", "birth_year": 2000, "email": email, "password": PASSWORD}
    user = check(await api.post("/auth/register", json=body), 201)
    return user["id"], await login(api, email, PASSWORD)


async def create_screening(api: httpx.AsyncClient, admin: dict, run: str) -> str:
    cinema = check(
        await api.post(
            "/admin/cinemas",
            json={"name": f"Race cinema {run}", "city": "Vilnius", "address": "Test g. 1", "opening_hours": {"open": "10:00", "close": "23:00"}},
            headers=admin,
        ),
        201,
    )
    layout = [{"row": "A", "seats": [{"number": n, "type": "standard"} for n in range(1, 11)]}]
    hall = check(
        await api.post(f"/admin/cinemas/{cinema['id']}/halls", json={"name": "Race hall", "formats": ["2D"], "layout": layout}, headers=admin),
        201,
    )
    movie = check(
        await api.post(
            "/admin/movies",
            json={
                "title": f"Race movie {run}",
                "description": "A movie for the race test.",
                "genres": ["test"],
                "duration_min": 90,
                "age_rating": "V",
                "release_date": "2026-01-01",
                "languages": ["en"],
            },
            headers=admin,
        ),
        201,
    )
    tomorrow = (datetime.now(UTC) + timedelta(days=1)).replace(hour=18, minute=0, second=0, microsecond=0)
    screening = check(
        await api.post(
            "/admin/screenings",
            json={
                "movie_id": movie["id"],
                "hall_id": hall["id"],
                "starts_at": tomorrow.isoformat(),
                "format": "2D",
                "language": "en",
                "prices": {"standard": "8.00", "vip": "12.00", "wheelchair": "6.00"},
            },
            headers=admin,
        ),
        201,
    )
    return screening["id"]


def summary(title: str, codes: list[httpx.Response]) -> Counter:
    counts = Counter(f"{r.status_code} {r.json()['error']['code'] if r.status_code >= 400 else 'ok'}" for r in codes)
    print(f"\n{title}")
    for outcome, count in sorted(counts.items()):
        print(f"  {count:3} x {outcome}")
    return counts


async def main(users: int) -> None:
    run = secrets.token_hex(3)
    async with httpx.AsyncClient(base_url=API_URL, timeout=60) as api:
        admin = await login(api, ADMIN_EMAIL, ADMIN_PASSWORD)
        screening = await create_screening(api, admin, run)
        print(f"Screening {screening}; registering {users} users...")
        people = await asyncio.gather(*(new_user(api, run, n) for n in range(users)))

        # Round 1: everyone holds A-1 at once.
        holds = await asyncio.gather(
            *(api.post(f"/screenings/{screening}/holds", json={"seat": "A-1"}, headers=h) for _, h in people)
        )
        summary(f"Round 1: {users} users hold seat A-1 at once (Redis SET NX)", holds)
        winner = next(people[i][1] for i, r in enumerate(holds) if r.status_code == 201)

        # Round 2: the holder clicks "buy" many times at once.
        body = {"screening_id": screening, "seats": ["A-1"]}
        buys = await asyncio.gather(*(api.post("/orders", json=body, headers=winner) for _ in range(users)))
        round2 = summary(f"Round 2: the holder sends {users} checkouts of A-1 at once", buys)

        # Round 3: straight into MongoDB, no API and no holds.
        mongo = AsyncMongoClient(MONGO_URL, tz_aware=True)
        orders = mongo[MONGO_DB].orders
        starts_at = datetime.fromisoformat(check(await api.get(f"/screenings/{screening}"))["starts_at"])

        async def insert_order(user_id: str) -> str:
            doc = {
                "user_id": ObjectId(user_id),
                "screening_id": ObjectId(screening),
                "screening_starts_at": starts_at,
                "tickets": [
                    {"code": secrets.token_urlsafe(16), "seat": "A-2", "seat_type": "standard", "price": Decimal128("8.00"), "scanned_at": None}
                ],
                "total": Decimal128("8.00"),
                "discount_percent": 0,
                "promo_code": None,
                "status": "paid",
                "created_at": datetime.now(UTC),
                "refunded_at": None,
            }
            try:
                await orders.insert_one(doc)
                return "inserted"
            except DuplicateKeyError:
                return "rejected by the unique index (E11000)"

        results = Counter(await asyncio.gather(*(insert_order(uid) for uid, _ in people)))
        await mongo.close()
        print(f"\nRound 3: {users} paid orders for A-2 inserted straight into MongoDB at once")
        for outcome, count in sorted(results.items()):
            print(f"  {count:3} x {outcome}")

        seats = check(await api.get(f"/screenings/{screening}/seats"))
        sold = [s["id"] for row in seats["rows"] for s in row["seats"] if s["state"] == "sold"]
        print(f"\nSold seats: {sold}")
        ok = round2["201 ok"] == 1 and results["inserted"] == 1 and sold == ["A-1", "A-2"]
        print("PASS: every seat was sold exactly once" if ok else "FAIL: a seat was sold more than once")
        raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--users", type=int, default=50, help="how many parallel users (default 50)")
    asyncio.run(main(parser.parse_args().users))
