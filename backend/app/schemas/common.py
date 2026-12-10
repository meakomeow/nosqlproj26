from typing import Any

from pydantic import BaseModel, ConfigDict


class RequestModel(BaseModel):
    """Base for request bodies.

    Unknown fields are an error, and typed fields accept only plain values, so a request
    can't smuggle MongoDB operators such as ``{"$ne": null}`` into a query.
    """

    model_config = ConfigDict(extra="forbid")


class ErrorBody(BaseModel):
    code: str
    message: str
    details: Any = None


class ErrorResponse(BaseModel):
    """The shape of every error response."""

    error: ErrorBody
