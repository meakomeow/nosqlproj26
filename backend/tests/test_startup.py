"""Startup safety: no writes before the database is set up, and no default admin."""

from app.config import Settings
from tests.conftest import register


def test_requests_get_503_until_database_setup_is_done(client):
    client.app.state.db_ready = False
    try:
        res = client.post(
            "/auth/register",
            json={"name": "A", "surname": "B", "birth_year": 1990, "email": "a@example.com", "password": "password1"},
        )
        assert res.status_code == 503
        assert res.json()["error"]["code"] == "database_not_ready"
        assert client.get("/movies").status_code == 503

        health = client.get("/health")
        assert health.status_code == 503
        assert health.json()["setup"] == "pending"
    finally:
        client.app.state.db_ready = True

    register(client)


def test_no_admin_account_unless_configured(monkeypatch):
    monkeypatch.delenv("DEV_ADMIN_EMAIL", raising=False)
    monkeypatch.delenv("DEV_ADMIN_PASSWORD", raising=False)
    defaults = Settings(_env_file=None)
    assert defaults.dev_admin_email == ""
    assert defaults.dev_admin_password == ""
