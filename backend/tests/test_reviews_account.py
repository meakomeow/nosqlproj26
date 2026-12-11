"""Step 8: reviews (FR9), the watchlist (FR10) and the data export (FR11)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from bson import ObjectId

from tests.test_catalog import create_movie
from tests.test_orders import hold_and_buy
from tests.test_seats import show  # noqa: F401  (a fixture)
from tests.test_tickets import open_doors, scan, staff  # noqa: F401  (staff is a fixture)


def attend(client, show: dict, staff: dict, mongo_db, seat: str, who: str = "ona") -> dict:
    """Buy a ticket and have it scanned at the entrance."""
    order = hold_and_buy(client, show, [seat], who=who)
    open_doors(mongo_db, order)
    assert scan(client, show["id"], order["tickets"][0]["code"], staff).status_code == 200
    return order


def review(client, show: dict, who: str = "ona", rating: int = 8, text: str = "Great"):
    return client.post(f"/movies/{show['movie']['id']}/reviews", json={"rating": rating, "text": text}, headers=show[who])


# Reviews


def test_only_people_who_saw_the_movie_can_review_it(client, show, staff, mongo_db):
    res = review(client, show)
    assert res.status_code == 403
    assert res.json()["error"]["code"] == "not_attended"

    # A ticket that was bought but never scanned isn't a visit.
    order = hold_and_buy(client, show, ["A-1"])
    assert review(client, show).status_code == 403

    open_doors(mongo_db, order)
    scan(client, show["id"], order["tickets"][0]["code"], staff)
    res = review(client, show, rating=9, text="  Loved the sound.  ")
    assert res.status_code == 201, res.text
    assert res.json()["rating"] == 9
    assert res.json()["text"] == "Loved the sound."
    assert res.json()["author"] == "Ona J."


def test_one_review_per_user_and_movie(client, show, staff, mongo_db):
    attend(client, show, staff, mongo_db, "A-1")
    assert review(client, show).status_code == 201

    res = review(client, show)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "already_reviewed"


def test_parallel_reviews_by_one_user_save_one(client, show, staff, mongo_db):
    attend(client, show, staff, mongo_db, "A-1")
    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(lambda _: review(client, show).status_code, range(8)))
    assert sorted(codes) == [201] + [409] * 7
    assert mongo_db.reviews.count_documents({}) == 1


def test_reviews_and_cached_rating(client, show, staff, mongo_db):
    movie_id = show["movie"]["id"]
    empty = client.get(f"/movies/{movie_id}/rating")
    assert empty.json() == {"movie_id": movie_id, "average": None, "count": 0}

    attend(client, show, staff, mongo_db, "A-1", who="ona")
    attend(client, show, staff, mongo_db, "A-2", who="petras")
    review(client, show, who="ona", rating=8)

    first = client.get(f"/movies/{movie_id}/rating")
    assert first.headers["X-Cache"] == "MISS"
    assert first.json()["average"] == 8.0
    second = client.get(f"/movies/{movie_id}/rating")
    assert second.headers["X-Cache"] == "HIT"

    # A new review clears the cached rating.
    review(client, show, who="petras", rating=5)
    third = client.get(f"/movies/{movie_id}/rating")
    assert third.headers["X-Cache"] == "MISS"
    assert third.json() == {"movie_id": movie_id, "average": 6.5, "count": 2}

    listed = client.get(f"/movies/{movie_id}/reviews").json()
    assert [(r["author"], r["rating"]) for r in listed] == [("Petras J.", 5), ("Ona J.", 8)]


def test_reviews_come_a_page_at_a_time(client, show, mongo_db):
    """Paging by (created_at, _id): reviews written in the same millisecond are neither skipped nor repeated."""
    movie_id = ObjectId(show["movie"]["id"])
    same_time = datetime(2026, 1, 5, 12, 0, tzinfo=UTC)
    times = [same_time] * 5 + [same_time - timedelta(minutes=i) for i in range(1, 4)]
    docs = [
        {"_id": ObjectId(), "user_id": ObjectId(), "movie_id": movie_id, "rating": 7, "text": "", "created_at": t}
        for t in times
    ]
    mongo_db.reviews.insert_many(docs)
    expected = [str(d["_id"]) for d in sorted(docs, key=lambda d: (d["created_at"], d["_id"]), reverse=True)]

    seen, before = [], None
    while True:
        params = {"limit": 3} | ({"before": before} if before else {})
        page = client.get(f"/movies/{movie_id}/reviews", params=params).json()
        seen += [r["id"] for r in page]
        if len(page) < 3:
            break
        before = page[-1]["id"]
    assert seen == expected
    assert client.get(f"/movies/{movie_id}/reviews").json()[0]["author"] == "Former user"

    assert client.get(f"/movies/{movie_id}/reviews", params={"limit": 0}).status_code == 422
    assert client.get(f"/movies/{movie_id}/reviews", params={"limit": 101}).status_code == 422
    assert client.get(f"/movies/{movie_id}/reviews", params={"before": "nope"}).status_code == 404
    other = client.get(f"/movies/{movie_id}/reviews", params={"before": str(ObjectId())})
    assert other.status_code == 404


def test_old_review_index_is_replaced(client, mongo_db):
    """A database set up before paging has the old index; startup drops it and adds the new one."""
    import asyncio

    from pymongo import AsyncMongoClient

    from app.config import settings
    from app.db.init_db import init_mongo

    mongo_db.reviews.drop_index("movie_reviews_page")
    mongo_db.reviews.create_index([("movie_id", 1), ("created_at", -1)], name="movie_reviews")

    async def setup():
        async_client = AsyncMongoClient(settings.mongo_url)
        try:
            await init_mongo(async_client[settings.mongo_db])
            await init_mongo(async_client[settings.mongo_db])  # still fine the second time
        finally:
            await async_client.close()

    asyncio.run(setup())
    names = set(mongo_db.reviews.index_information())
    assert "movie_reviews" not in names
    assert "movie_reviews_page" in names


def test_invalid_reviews(client, show, staff, mongo_db):
    attend(client, show, staff, mongo_db, "A-1")
    for bad in ({"rating": 0}, {"rating": 11}, {"rating": "eight"}, {"rating": 8, "text": "x" * 2001}, {"rating": 8, "user_id": "x"}):
        res = client.post(f"/movies/{show['movie']['id']}/reviews", json=bad, headers=show["ona"])
        assert res.status_code == 422, bad
    assert client.post("/movies/0123456789abcdef01234567/reviews", json={"rating": 8}, headers=show["ona"]).status_code == 404
    assert client.get("/movies/0123456789abcdef01234567/rating").status_code == 404
    assert client.post(f"/movies/{show['movie']['id']}/reviews", json={"rating": 8}).status_code == 401


# Watchlist


def test_watchlist_add_twice_and_remove(client, show):
    ona = show["ona"]
    movie = show["movie"]
    other = create_movie(client, show["admin"], title="Arrival")

    assert client.get("/users/me/watchlist", headers=ona).json() == []
    res = client.put(f"/users/me/watchlist/{movie['id']}", headers=ona)
    assert res.status_code == 200
    client.put(f"/users/me/watchlist/{other['id']}", headers=ona)
    res = client.put(f"/users/me/watchlist/{movie['id']}", headers=ona)  # again: no duplicate
    assert [m["id"] for m in res.json()] == [movie["id"], other["id"]]

    assert client.delete(f"/users/me/watchlist/{movie['id']}", headers=ona).status_code == 204
    assert client.delete(f"/users/me/watchlist/{movie['id']}", headers=ona).status_code == 204
    assert [m["title"] for m in client.get("/users/me/watchlist", headers=ona).json()] == ["Arrival"]

    assert client.put("/users/me/watchlist/0123456789abcdef01234567", headers=ona).status_code == 404
    assert client.get("/users/me/watchlist").status_code == 401
    assert client.get("/users/me/watchlist", headers=show["petras"]).json() == []


def test_parallel_watchlist_adds_keep_one_copy(client, show, mongo_db):
    url = f"/users/me/watchlist/{show['movie']['id']}"
    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(lambda _: client.put(url, headers=show["ona"]).status_code, range(8)))
    assert codes == [200] * 8
    assert mongo_db.users.find_one({"email": "ona@example.com"})["watchlist"] == [mongo_db.movies.find_one()["_id"]]


# Data export


def test_export_has_profile_orders_reviews_and_watchlist(client, show, staff, mongo_db):
    order = attend(client, show, staff, mongo_db, "A-1")
    review(client, show, rating=9, text="Great")
    client.put(f"/users/me/watchlist/{show['movie']['id']}", headers=show["ona"])

    res = client.get("/users/me/export", headers=show["ona"])
    assert res.status_code == 200
    assert res.headers["Content-Disposition"].startswith('attachment; filename="cinema-data-')
    data = res.json()

    assert data["profile"]["email"] == "ona@example.com"
    assert "password_hash" not in data["profile"]
    assert [o["id"] for o in data["orders"]] == [order["id"]]
    assert data["orders"][0]["tickets"][0]["scanned_at"] is not None
    assert data["reviews"] == [
        {
            "movie_id": show["movie"]["id"],
            "movie_title": show["movie"]["title"],
            "rating": 9,
            "text": "Great",
            "created_at": data["reviews"][0]["created_at"],
        }
    ]
    assert data["watchlist"] == [{"id": show["movie"]["id"], "title": show["movie"]["title"]}]

    # Another user's export has none of it.
    other = client.get("/users/me/export", headers=show["petras"]).json()
    assert other["orders"] == other["reviews"] == other["watchlist"] == []
    assert client.get("/users/me/export").status_code == 401
