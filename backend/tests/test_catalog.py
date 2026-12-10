"""Step 3: cinemas, halls and movies (FR2, part of FR3)."""

from concurrent.futures import ThreadPoolExecutor

from tests.conftest import login, register

CINEMA = {"name": "Forum Cinemas Akropolis", "city": "Vilnius", "address": "Ozo g. 25", "opening_hours": {"open": "10:00", "close": "01:00"}}

LAYOUT = [
    {"row": "A", "seats": [{"number": n, "type": "standard"} for n in range(1, 6)]},
    {"row": "B", "seats": [{"number": 1, "type": "wheelchair"}, {"number": 2, "type": "vip"}, {"number": 3, "type": "vip"}]},
]

MOVIE = {
    "title": "Dune: Part Two",
    "description": "Paul Atreides unites with the Fremen.",
    "genres": ["sci-fi", "drama", "sci-fi"],
    "duration_min": 120,
    "age_rating": "N-13",
    "release_date": "2024-03-01",
    "languages": ["en"],
    "cast": [{"name": "Timothée Chalamet", "character": "Paul Atreides"}],
    "directors": ["Denis Villeneuve"],
}


def create_cinema(client, admin, **overrides) -> dict:
    res = client.post("/admin/cinemas", json=CINEMA | overrides, headers=admin)
    assert res.status_code == 201, res.text
    return res.json()


def create_hall(client, admin, cinema_id: str, name: str = "Hall 1", layout=None, formats=("2D", "3D")) -> dict:
    body = {"name": name, "formats": list(formats), "layout": layout or LAYOUT}
    res = client.post(f"/admin/cinemas/{cinema_id}/halls", json=body, headers=admin)
    assert res.status_code == 201, res.text
    return res.json()


def create_movie(client, admin, **overrides) -> dict:
    res = client.post("/admin/movies", json=MOVIE | overrides, headers=admin)
    assert res.status_code == 201, res.text
    return res.json()


def test_admin_creates_cinema_hall_and_movie_that_anyone_can_read(client, admin):
    cinema = create_cinema(client, admin)
    assert cinema["version"] == 1
    hall = create_hall(client, admin, cinema["id"])
    assert hall["seat_count"] == 8
    movie = create_movie(client, admin)
    assert movie["genres"] == ["sci-fi", "drama"]  # repeats dropped

    assert client.get("/cinemas").json() == [cinema]
    assert client.get("/cinemas", params={"city": "Kaunas"}).json() == []
    assert client.get(f"/cinemas/{cinema['id']}").json() == cinema
    assert client.get(f"/cinemas/{cinema['id']}/halls").json() == [hall]
    assert client.get(f"/halls/{hall['id']}").json() == hall
    assert client.get("/movies").json() == [movie]
    assert client.get("/movies", params={"genre": "comedy"}).json() == []
    assert client.get(f"/movies/{movie['id']}").json() == movie


def test_only_admins_manage_the_catalogue(client):
    register(client)
    customer = login(client, "jonas@example.com", "secret-password")
    assert client.post("/admin/cinemas", json=CINEMA).status_code == 401
    assert client.post("/admin/cinemas", json=CINEMA, headers=customer).status_code == 403
    assert client.post("/admin/movies", json=MOVIE, headers=customer).status_code == 403


def test_unknown_ids_are_404(client, admin):
    for path in ("/cinemas/not-an-id", "/cinemas/0123456789abcdef01234567", "/halls/0123456789abcdef01234567", "/movies/x"):
        assert client.get(path).status_code == 404, path
    res = client.post("/admin/cinemas/0123456789abcdef01234567/halls", json={"name": "H", "formats": ["2D"], "layout": LAYOUT}, headers=admin)
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "cinema_not_found"


def test_cinema_name_is_unique_within_a_city(client, admin):
    create_cinema(client, admin)
    res = client.post("/admin/cinemas", json=CINEMA, headers=admin)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "cinema_name_taken"
    create_cinema(client, admin, city="Kaunas")


def test_hall_name_is_unique_within_a_cinema(client, admin):
    cinema = create_cinema(client, admin)
    create_hall(client, admin, cinema["id"])
    res = client.post(f"/admin/cinemas/{cinema['id']}/halls", json={"name": "Hall 1", "formats": ["2D"], "layout": LAYOUT}, headers=admin)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "hall_name_taken"


def test_hall_layout_validation(client, admin):
    cinema = create_cinema(client, admin)
    url = f"/admin/cinemas/{cinema['id']}/halls"

    duplicate_seat = [{"row": "A", "seats": [{"number": 1}, {"number": 2}, {"number": 1}]}]
    res = client.post(url, json={"name": "H", "formats": ["2D"], "layout": duplicate_seat}, headers=admin)
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "duplicate_seats"
    assert res.json()["error"]["details"]["seats"] == ["A-1"]

    duplicate_row = [{"row": "A", "seats": [{"number": 1}]}, {"row": "A", "seats": [{"number": 2}]}]
    res = client.post(url, json={"name": "H", "formats": ["2D"], "layout": duplicate_row}, headers=admin)
    assert res.status_code == 422
    assert res.json()["error"]["details"]["rows"] == ["A"]

    for bad_layout in (
        [{"row": "A", "seats": [{"number": 1, "type": "sofa"}]}],  # unknown seat type
        [{"row": "a", "seats": [{"number": 1}]}],  # row names are capital letters
        [{"row": "A", "seats": [{"number": 0}]}],  # seat numbers start at 1
        [{"row": "A", "seats": []}],  # empty row
        [],  # no rows
    ):
        res = client.post(url, json={"name": "H", "formats": ["2D"], "layout": bad_layout}, headers=admin)
        assert res.status_code == 422, bad_layout
        assert res.json()["error"]["code"] == "validation_failed"

    res = client.post(url, json={"name": "H", "formats": ["4D"], "layout": LAYOUT}, headers=admin)
    assert res.status_code == 422


def test_invalid_movie_data(client, admin):
    for bad in (
        {"duration_min": 0},
        {"age_rating": "PG-13"},
        {"languages": []},
        {"poster_url": "javascript:alert(1)"},
        {"title": {"$ne": None}},
        {"version": 5},  # the version isn't set by the client on create
    ):
        res = client.post("/admin/movies", json=MOVIE | bad, headers=admin)
        assert res.status_code == 422, bad


def test_update_needs_the_current_version(client, admin):
    movie = create_movie(client, admin)
    url = f"/admin/movies/{movie['id']}"

    # Two admins read version 1 and both save: the first wins, the second gets 409.
    first = client.put(url, json=MOVIE | {"title": "Dune 2", "version": 1}, headers=admin)
    assert first.status_code == 200
    assert first.json()["version"] == 2
    second = client.put(url, json=MOVIE | {"title": "Dune Two", "version": 1}, headers=admin)
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "version_conflict"
    assert second.json()["error"]["details"]["current_version"] == 2
    assert client.get(f"/movies/{movie['id']}").json()["title"] == "Dune 2"

    # After reloading, the second admin can save.
    third = client.put(url, json=MOVIE | {"title": "Dune Two", "version": 2}, headers=admin)
    assert third.status_code == 200
    assert third.json()["version"] == 3

    missing = client.put("/admin/movies/0123456789abcdef01234567", json=MOVIE | {"version": 1}, headers=admin)
    assert missing.status_code == 404
    assert client.put(url, json=MOVIE, headers=admin).status_code == 422  # version is required


def test_parallel_updates_with_one_version_let_exactly_one_through(client, admin):
    cinema = create_cinema(client, admin)
    url = f"/admin/cinemas/{cinema['id']}"

    def save(n: int) -> int:
        return client.put(url, json=CINEMA | {"address": f"Street {n}", "version": 1}, headers=admin).status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(save, range(8)))
    assert sorted(codes) == [200] + [409] * 7
    assert client.get(url.removeprefix("/admin")).json()["version"] == 2


def test_update_hall_and_cinema(client, admin):
    cinema = create_cinema(client, admin)
    hall = create_hall(client, admin, cinema["id"])

    new_layout = [{"row": "A", "seats": [{"number": 1}, {"number": 2}]}]
    res = client.put(f"/admin/halls/{hall['id']}", json={"name": "Hall 1", "formats": ["IMAX"], "layout": new_layout, "version": 1}, headers=admin)
    assert res.status_code == 200
    assert res.json()["seat_count"] == 2
    assert res.json()["formats"] == ["IMAX"]
    assert res.json()["cinema_id"] == cinema["id"]

    bad = [{"row": "A", "seats": [{"number": 1}, {"number": 1}]}]
    res = client.put(f"/admin/halls/{hall['id']}", json={"name": "Hall 1", "formats": ["2D"], "layout": bad, "version": 2}, headers=admin)
    assert res.status_code == 422

    res = client.put(f"/admin/cinemas/{cinema['id']}", json=CINEMA | {"name": "Akropolis", "version": 1}, headers=admin)
    assert res.status_code == 200
    assert res.json()["name"] == "Akropolis"


def test_delete_refuses_while_something_refers_to_it(client, admin):
    cinema = create_cinema(client, admin)
    hall = create_hall(client, admin, cinema["id"])

    res = client.delete(f"/admin/cinemas/{cinema['id']}", headers=admin)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "cinema_has_halls"

    assert client.delete(f"/admin/halls/{hall['id']}", headers=admin).status_code == 204
    assert client.delete(f"/admin/cinemas/{cinema['id']}", headers=admin).status_code == 204
    assert client.get(f"/cinemas/{cinema['id']}").status_code == 404
    assert client.delete(f"/admin/cinemas/{cinema['id']}", headers=admin).status_code == 404

    movie = create_movie(client, admin)
    assert client.delete(f"/admin/movies/{movie['id']}", headers=admin).status_code == 204
