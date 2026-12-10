from fastapi.testclient import TestClient

from app.main import app


def test_health_reports_every_service():
    with TestClient(app) as client:
        res = client.get("/health")

    body = res.json()
    assert set(body["services"]) == {"mongo", "redis", "clickhouse", "elasticsearch"}
    # 200 when everything is up, 503 when something isn't; both are valid in CI without Docker.
    assert res.status_code == (200 if body["status"] == "ok" else 503)
