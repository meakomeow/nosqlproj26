"""Step 4: screenings, the schedule and movie pages (FR3, FR4)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from bson import ObjectId

from tests.conftest import login, register
from tests.test_catalog import CINEMA, MOVIE, create_cinema, create_hall, create_movie

TZ = ZoneInfo("Europe/Vilnius")
PRICES = {"standard": "8.50", "vip": "12.00", "wheelchair": "6.00"}


def local(days_ahead: int, hour: int, minute: int = 0) -> datetime:
    """A local cinema time ``days_ahead`` days from today."""
    day = datetime.now(TZ).date() + timedelta(days=days_ahead)
    return datetime.combine(day, time(hour, minute), tzinfo=TZ)


@pytest.fixture
def catalog(client, admin) -> dict:
    """A cinema with two halls, a 120-minute movie, and the admin header to change them."""
    cinema = create_cinema(client, admin)
    return {
        "admin": admin,
        "cinema": cinema,
        "hall": create_hall(client, admin, cinema["id"], "Hall 1"),
        "other_hall": create_hall(client, admin, cinema["id"], "Hall 2"),
        "movie": create_movie(client, admin),
    }


def screening_body(catalog: dict, starts_at: datetime, hall: str = "hall", **overrides) -> dict:
    return {
        "movie_id": catalog["movie"]["id"],
        "hall_id": catalog[hall]["id"],
        "starts_at": starts_at.isoformat(),
        "format": "2D",
        "language": "en",
        "subtitles": "lt",
        "prices": PRICES,
    } | overrides


def schedule(client, catalog, starts_at: datetime, hall: str = "hall", **overrides):
    return client.post("/admin/screenings", json=screening_body(catalog, starts_at, hall, **overrides), headers=catalog["admin"])


def test_screening_occupies_its_time_plus_cleaning(client, catalog, mongo_db):
    start = local(2, 18)
    res = schedule(client, catalog, start)
    assert res.status_code == 201, res.text
    body = res.json()
    assert datetime.fromisoformat(body["starts_at"]) == start
    assert datetime.fromisoformat(body["ends_at"]) == start + timedelta(minutes=120)
    assert body["cinema_id"] == catalog["cinema"]["id"]
    assert body["status"] == "scheduled"
    assert body["prices"] == {"standard": "8.50", "vip": "12.00", "wheelchair": "6.00"}

    # 120 minutes of film + 15 of cleaning = 9 slots: 18:00, 18:15, ..., 20:00.
    stored = mongo_db.screenings.find_one({"_id": ObjectId(body["id"])})
    assert len(stored["slots"]) == 9
    assert stored["slots"][0] == start.astimezone(UTC)
    assert stored["slots"][-1] == (start + timedelta(minutes=120)).astimezone(UTC)


def test_overlapping_screening_gets_409(client, catalog):
    first = schedule(client, catalog, local(2, 18)).json()

    res = schedule(client, catalog, local(2, 20))  # the film ends at 20:00, cleaning until 20:15
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "hall_busy"
    assert [s["id"] for s in res.json()["error"]["details"]["conflicting_screenings"]] == [first["id"]]

    assert schedule(client, catalog, local(2, 17)).status_code == 409  # runs into the first one
    assert schedule(client, catalog, local(2, 20, 15)).status_code == 201  # right after cleaning
    assert schedule(client, catalog, local(2, 18), hall="other_hall").status_code == 201  # another hall


def test_parallel_overlapping_screenings_let_exactly_one_through(client, catalog):
    starts = [local(3, 18) + timedelta(minutes=15 * n) for n in range(8)]  # 18:00 to 19:45, all overlapping
    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(lambda s: schedule(client, catalog, s).status_code, starts))
    assert sorted(codes) == [201] + [409] * 7


def test_cancelled_screening_frees_its_time(client, catalog):
    first = schedule(client, catalog, local(2, 18)).json()
    assert schedule(client, catalog, local(2, 19)).status_code == 409

    res = client.post(f"/admin/screenings/{first['id']}/cancel", headers=catalog["admin"])
    assert res.status_code == 200
    assert res.json()["status"] == "cancelled"
    assert schedule(client, catalog, local(2, 19)).status_code == 201

    again = client.post(f"/admin/screenings/{first['id']}/cancel", headers=catalog["admin"])
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "already_cancelled"


def test_screening_rules(client, catalog, admin):
    def error(res) -> str:
        assert res.status_code == 422, res.text
        return res.json()["error"]["code"]

    assert error(schedule(client, catalog, local(2, 18, 10))) == "not_on_grid"
    assert error(schedule(client, catalog, local(-1, 18))) == "starts_in_past"
    assert error(schedule(client, catalog, local(2, 18), format="IMAX")) == "format_not_supported"
    assert error(schedule(client, catalog, local(2, 18), language="lt")) == "language_not_available"
    assert error(schedule(client, catalog, local(2, 18), prices=PRICES | {"vip": "-1"})) == "validation_failed"
    assert error(schedule(client, catalog, local(2, 18), movie_id="nope")) == "validation_failed"

    naive = screening_body(catalog, local(2, 18)) | {"starts_at": "2030-01-01T18:00:00"}
    assert error(client.post("/admin/screenings", json=naive, headers=admin)) == "validation_failed"

    res = schedule(client, catalog, local(2, 18), movie_id="0123456789abcdef01234567")
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "movie_not_found"


def test_only_admins_schedule_and_cancel(client, catalog):
    register(client)
    customer = login(client, "jonas@example.com", "secret-password")
    res = client.post("/admin/screenings", json=screening_body(catalog, local(2, 18)), headers=customer)
    assert res.status_code == 403
    screening = schedule(client, catalog, local(2, 18)).json()
    assert client.post(f"/admin/screenings/{screening['id']}/cancel", headers=customer).status_code == 403


def test_schedule_by_date_cinema_and_movie(client, catalog, admin):
    other_movie = create_movie(client, admin, title="Arrival", duration_min=116)
    other_cinema = create_cinema(client, admin, city="Kaunas")
    kaunas_hall = create_hall(client, admin, other_cinema["id"], "Didžioji")
    catalog["kaunas_hall"] = kaunas_hall

    late = schedule(client, catalog, local(2, 21)).json()
    early = schedule(client, catalog, local(2, 10), movie_id=other_movie["id"]).json()
    kaunas = schedule(client, catalog, local(2, 18), hall="kaunas_hall").json()
    schedule(client, catalog, local(3, 18))  # another day
    cancelled = schedule(client, catalog, local(2, 14), hall="other_hall").json()
    client.post(f"/admin/screenings/{cancelled['id']}/cancel", headers=admin)

    day = local(2, 0).date().isoformat()

    def ids(**params) -> list[str]:
        res = client.get("/schedule", params={"date": day, **params})
        assert res.status_code == 200, res.text
        return [s["id"] for s in res.json()["screenings"]]

    assert ids() == [early["id"], kaunas["id"], late["id"]]  # by start time, no cancelled ones
    assert ids(cinema_id=catalog["cinema"]["id"]) == [early["id"], late["id"]]
    assert ids(movie_id=other_movie["id"]) == [early["id"]]

    item = client.get("/schedule", params={"date": day, "cinema_id": other_cinema["id"]}).json()["screenings"][0]
    assert item["movie"]["title"] == MOVIE["title"]
    assert item["cinema"] == {"id": other_cinema["id"], "name": CINEMA["name"], "city": "Kaunas"}
    assert item["hall"] == {"id": kaunas_hall["id"], "name": "Didžioji"}

    assert client.get("/schedule").json()["date"] == datetime.now(TZ).date().isoformat()
    assert client.get("/schedule", params={"date": "tomorrow"}).status_code == 422


def test_second_schedule_request_is_a_cache_hit(client, catalog, admin):
    schedule(client, catalog, local(2, 18))
    params = {"date": local(2, 0).date().isoformat()}

    first = client.get("/schedule", params=params)
    second = client.get("/schedule", params=params)
    assert first.headers["X-Cache"] == "MISS"
    assert second.headers["X-Cache"] == "HIT"
    assert first.json() == second.json()

    # A new screening clears the cache, so it shows up at once.
    schedule(client, catalog, local(2, 21))
    third = client.get("/schedule", params=params)
    assert third.headers["X-Cache"] == "MISS"
    assert len(third.json()["screenings"]) == 2

    # So does a movie change.
    movie = catalog["movie"]
    client.put(f"/admin/movies/{movie['id']}", json=MOVIE | {"title": "Dune 2", "version": 1}, headers=admin)
    fourth = client.get("/schedule", params=params)
    assert fourth.headers["X-Cache"] == "MISS"
    assert {s["movie"]["title"] for s in fourth.json()["screenings"]} == {"Dune 2"}


def test_movie_page_shows_upcoming_screenings_and_is_cached(client, catalog, admin):
    movie = catalog["movie"]
    soon = schedule(client, catalog, local(1, 18)).json()
    later = schedule(client, catalog, local(5, 18)).json()
    schedule(client, catalog, local(20, 18))  # beyond the 14 days a movie page shows

    first = client.get(f"/movies/{movie['id']}/page")
    assert first.status_code == 200
    assert first.headers["X-Cache"] == "MISS"
    assert first.json()["movie"] == movie
    assert [s["id"] for s in first.json()["screenings"]] == [soon["id"], later["id"]]
    assert client.get(f"/movies/{movie['id']}/page").headers["X-Cache"] == "HIT"

    client.post(f"/admin/screenings/{soon['id']}/cancel", headers=admin)
    after_cancel = client.get(f"/movies/{movie['id']}/page")
    assert after_cancel.headers["X-Cache"] == "MISS"
    assert [s["id"] for s in after_cancel.json()["screenings"]] == [later["id"]]

    assert client.get("/movies/0123456789abcdef01234567/page").status_code == 404


def test_screening_details_and_cleanup_rules(client, catalog, admin):
    screening = schedule(client, catalog, local(2, 18)).json()
    assert client.get(f"/screenings/{screening['id']}").json() == screening
    assert client.get("/screenings/0123456789abcdef01234567").status_code == 404

    # A hall or movie with screenings can't be deleted.
    res = client.delete(f"/admin/halls/{catalog['hall']['id']}", headers=admin)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "hall_has_screenings"
    res = client.delete(f"/admin/movies/{catalog['movie']['id']}", headers=admin)
    assert res.json()["error"]["code"] == "movie_has_screenings"
