"""Turn errors into JSON responses of one shape: {"error": {"code", "message", "details"}}."""

import logging

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pymongo.errors import DuplicateKeyError, WriteError

from app.domain.errors import DomainError

log = logging.getLogger(__name__)


def _error(status: int, code: str, message: str, details: object = None) -> JSONResponse:
    body = {"error": {"code": code, "message": message, "details": details}}
    return JSONResponse(status_code=status, content=jsonable_encoder(body))


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def domain_error(_: Request, exc: DomainError) -> JSONResponse:
        return _error(exc.status_code, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = [{"field": ".".join(str(p) for p in e["loc"]), "message": e["msg"]} for e in exc.errors()]
        return _error(422, "validation_failed", "Request data is invalid", details)

    @app.exception_handler(DuplicateKeyError)
    async def duplicate_key(_: Request, exc: DuplicateKeyError) -> JSONResponse:
        # Repositories translate the unique indexes they expect; this catches any they don't.
        log.warning("Unhandled duplicate key: %s", exc.details)
        return _error(409, "conflict", "This conflicts with existing data")

    @app.exception_handler(WriteError)
    async def write_error(_: Request, exc: WriteError) -> JSONResponse:
        # Code 121: the document failed the collection's $jsonSchema validator.
        # Requests are validated before they reach MongoDB, so this means a bug.
        log.error("MongoDB rejected a write: %s", exc.details)
        return _error(500, "invalid_document", "The database rejected invalid data")
