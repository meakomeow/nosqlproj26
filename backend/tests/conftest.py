"""Test setup: separate MongoDB and Redis databases, emptied before every test, a separate
ClickHouse database and a separate Elasticsearch index.

The tests need the databases running, which ``docker compose up`` provides.
Run them with: docker compose exec backend pytest
"""

import os
import re

# Point the app at test databases before it reads its settings.
os.environ["MONGO_DB"] = "cinema_test"
os.environ["REDIS_URL"] = re.sub(r"/\d+$", "", os.environ.get("REDIS_URL", "redis://localhost:6379/0")) + "/15"
os.environ["CLICKHOUSE_DB"] = "cinema_test"
os.environ["ELASTICSEARCH_INDEX"] = "movies_test"
os.environ["DEV_ADMIN_EMAIL"] = "admin@example.org"
os.environ["DEV_ADMIN_PASSWORD"] = "admin-password"

import clickhouse_connect  # noqa: E402
import pytest  # noqa: E402
import redis  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pymongo import MongoClient  # noqa: E402

from app.config import settings  # noqa: E402
from app.db.collections import ALL_COLLECTIONS  # noqa: E402
from app.main import app  # noqa: E402

ADMIN = {"email": "admin@example.org", "password": "admin-password"}


@pytest.fixture(scope="session")
def mongo_db():
    """A plain (non-async) handle on the test database, for setting up and checking data."""
    client = MongoClient(settings.mongo_url, serverSelectionTimeoutMS=3000, tz_aware=True)
    yield client[settings.mongo_db]
    client.close()


@pytest.fixture(scope="session")
def redis_client():
    r = redis.Redis.from_url(settings.redis_url, decode_responses=True)
    yield r
    r.close()


@pytest.fixture(scope="session")
def clickhouse():
    """A plain (non-async) client on the test ClickHouse database."""
    login = {
        "host": settings.clickhouse_host,
        "port": settings.clickhouse_port,
        "username": settings.clickhouse_user,
        "password": settings.clickhouse_password,
    }
    bootstrap = clickhouse_connect.get_client(**login, database="default")
    bootstrap.command(f"CREATE DATABASE IF NOT EXISTS {settings.clickhouse_db}")
    bootstrap.close()
    client = clickhouse_connect.get_client(**login, database=settings.clickhouse_db)
    yield client
    client.close()


@pytest.fixture
def client(mongo_db, redis_client, clickhouse):
    """An API client on empty test databases. Starting it applies validators and indexes."""
    for spec in ALL_COLLECTIONS:
        # Delete documents but keep the collections, so validators and indexes stay.
        mongo_db[spec.name].delete_many({})
    redis_client.flushdb()
    # Events are written with async inserts that ClickHouse buffers. Flush the previous test's
    # first, or they could land after the truncate and show up in this test.
    clickhouse.command("SYSTEM FLUSH ASYNC INSERT QUEUE")
    clickhouse.command("TRUNCATE TABLE IF EXISTS events")
    with TestClient(app) as test_client:
        yield test_client


def register(client: TestClient, email: str = "jonas@example.com", password: str = "secret-password", **fields) -> dict:
    body = {"name": "Jonas", "surname": "Jonaitis", "birth_year": 2000, "email": email, "password": password, **fields}
    res = client.post("/auth/register", json=body)
    assert res.status_code == 201, res.text
    return res.json()


def login(client: TestClient, email: str, password: str) -> dict:
    """Log in and return the Authorization header for the session."""
    res = client.post("/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


@pytest.fixture
def admin(client) -> dict:
    """Authorization header of the development admin."""
    return login(client, ADMIN["email"], ADMIN["password"])
