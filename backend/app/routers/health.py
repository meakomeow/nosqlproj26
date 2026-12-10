import asyncio
from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Request, Response, status

from app.db.clients import Databases

router = APIRouter(tags=["health"])


async def _ping_clickhouse(dbs: Databases) -> None:
    client = await dbs.clickhouse()
    await client.query("SELECT 1")


@router.get("/health", summary="Check that every database answers")
async def health(request: Request, response: Response) -> dict:
    """Check that MongoDB, Redis, ClickHouse and Elasticsearch are reachable and database setup is done."""
    dbs: Databases = request.app.state.dbs
    checks: dict[str, Callable[[], Awaitable[object]]] = {
        "mongo": lambda: dbs.mongo.command("ping"),
        "redis": lambda: dbs.redis.ping(),
        "clickhouse": lambda: _ping_clickhouse(dbs),
        "elasticsearch": lambda: dbs.search.info(),
    }

    services: dict[str, str] = {}
    for name, check in checks.items():
        try:
            await asyncio.wait_for(check(), timeout=3)
            services[name] = "ok"
        except Exception as exc:  # report every failure, don't crash the health check
            services[name] = f"error: {type(exc).__name__}"

    # "pending" until validators and indexes are applied; other routes answer 503 meanwhile.
    setup = "done" if request.app.state.db_ready else "pending"
    healthy = setup == "done" and all(s == "ok" for s in services.values())
    if not healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ok" if healthy else "degraded", "setup": setup, "services": services}
