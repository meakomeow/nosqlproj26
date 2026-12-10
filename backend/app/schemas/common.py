from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

# A MongoDB id in a request body; anything else is a 422.
ObjectIdStr = Annotated[str, StringConstraints(pattern="^[0-9a-f]{24}$")]

# The version of a document the client read, sent back with an update (optimistic locking).
Version = Annotated[int, Field(ge=1, description="The `version` you read. 409 if someone changed it since.")]


def text(max_length: int = 200) -> Any:
    """A required string with surrounding spaces removed."""
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=max_length)]


def unique(items: list) -> list:
    """``items`` without repeats, in their first order."""
    return list(dict.fromkeys(items))


class RequestModel(BaseModel):
    """Base for request bodies.

    Unknown fields are an error, and typed fields accept only plain values, so a request
    can't smuggle MongoDB operators such as ``{"$ne": null}`` into a query.
    """

    model_config = ConfigDict(extra="forbid")


def example(body: dict[str, Any]) -> ConfigDict:
    """Config for a request body with a whole example, which Swagger's "Try it out" fills in.

    tests/test_docs.py checks that every example is valid.
    """
    return ConfigDict(extra="forbid", json_schema_extra={"examples": [body]})


class ErrorBody(BaseModel):
    code: str = Field(description="Stable and machine-readable; check this, not the message", examples=["seats_taken"])
    message: str = Field(examples=["Some seats are already sold"])
    details: Any = Field(default=None, examples=[{"seats": ["A-3"]}])


class ErrorResponse(BaseModel):
    """The shape of every error response."""

    error: ErrorBody
