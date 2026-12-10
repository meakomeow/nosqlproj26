"""OpenAPI error lists and the cache header, shared by the routers."""

from fastapi import Response

from app.schemas.common import ErrorResponse

ADMIN_ERRORS = {401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}}
LOGGED_IN = {401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}}
VERSION_CONFLICT = {409: {"model": ErrorResponse, "description": "Someone changed it since you read it (`version_conflict`)"}}

CACHE_HEADER = {"X-Cache": {"description": "`HIT` if the response came from the Redis cache, else `MISS`"}}


def mark_cache(response: Response, hit: bool) -> None:
    response.headers["X-Cache"] = "HIT" if hit else "MISS"
