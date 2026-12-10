"""Step 2: registration, login, sessions and roles (FR1)."""

from concurrent.futures import ThreadPoolExecutor

from tests.conftest import ADMIN, login, register


def test_register_and_login(client):
    user = register(client, email="Jonas@Example.com")
    assert user["email"] == "jonas@example.com"
    assert user["role"] == "customer"
    assert "password_hash" not in user

    headers = login(client, "JONAS@example.com", "secret-password")
    me = client.get("/users/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["id"] == user["id"]


def test_password_is_hashed(client, mongo_db):
    register(client)
    stored = mongo_db.users.find_one({"email": "jonas@example.com"})
    assert stored["password_hash"].startswith("$argon2")


def test_duplicate_email_is_rejected(client):
    register(client)
    res = client.post(
        "/auth/register",
        json={"name": "A", "surname": "B", "birth_year": 1990, "email": "JONAS@example.com", "password": "another-one"},
    )
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "email_taken"


def test_parallel_registrations_with_one_email_create_one_user(client, mongo_db):
    body = {"name": "A", "surname": "B", "birth_year": 1990, "email": "race@example.com", "password": "password1"}
    with ThreadPoolExecutor(max_workers=10) as pool:
        codes = list(pool.map(lambda _: client.post("/auth/register", json=body).status_code, range(10)))
    assert sorted(codes) == [201] + [409] * 9
    assert mongo_db.users.count_documents({"email": "race@example.com"}) == 1


def test_invalid_registration_data(client):
    base = {"name": "A", "surname": "B", "birth_year": 1990, "email": "a@example.com", "password": "password1"}
    for bad in (
        {"email": "not-an-email"},
        {"password": "short"},
        {"birth_year": 1850},
        {"birth_year": 3000},
        {"name": "   "},
        {"role": "admin"},  # can't register yourself as admin
        {"email": {"$ne": None}},  # operator injection
    ):
        res = client.post("/auth/register", json=base | bad)
        assert res.status_code == 422, bad
        assert res.json()["error"]["code"] == "validation_failed"


def test_wrong_password_and_unknown_email_look_the_same(client):
    register(client)
    wrong = client.post("/auth/login", json={"email": "jonas@example.com", "password": "nope-nope"})
    unknown = client.post("/auth/login", json={"email": "nobody@example.com", "password": "nope-nope"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_session_is_stored_in_redis_with_expiry(client, redis_client):
    register(client)
    headers = login(client, "jonas@example.com", "secret-password")
    token = headers["Authorization"].removeprefix("Bearer ")
    assert redis_client.get(f"session:{token}") is not None
    assert redis_client.ttl(f"session:{token}") > 0


def test_logout_ends_the_session(client):
    register(client)
    headers = login(client, "jonas@example.com", "secret-password")
    assert client.post("/auth/logout", headers=headers).status_code == 204
    assert client.get("/users/me", headers=headers).status_code == 401


def test_requests_without_a_valid_session(client):
    assert client.get("/users/me").status_code == 401
    assert client.get("/users/me", headers={"Authorization": "Bearer made-up"}).status_code == 401


def test_only_admins_can_change_roles(client):
    user = register(client)
    customer = login(client, "jonas@example.com", "secret-password")
    res = client.put(f"/admin/users/{user['id']}/role", json={"role": "staff"}, headers=customer)
    assert res.status_code == 403

    admin = login(client, ADMIN["email"], ADMIN["password"])
    res = client.put(f"/admin/users/{user['id']}/role", json={"role": "staff"}, headers=admin)
    assert res.status_code == 200
    assert res.json()["role"] == "staff"

    assert client.put("/admin/users/not-an-id/role", json={"role": "staff"}, headers=admin).status_code == 404
