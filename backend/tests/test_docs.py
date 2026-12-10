"""Step 12: the API documentation is complete and its examples are valid."""

import pytest

from app.main import app
from app.schemas.common import RequestModel


def all_subclasses(cls: type) -> list[type]:
    return [sub for direct in cls.__subclasses__() for sub in (direct, *all_subclasses(direct))]


def request_bodies() -> list[type[RequestModel]]:
    """The models the docs show as a whole request body (nested parts like a seat row are left out)."""
    models = {m.__name__: m for m in all_subclasses(RequestModel)}
    names = set()
    for operations in app.openapi()["paths"].values():
        for op in operations.values():
            schema = op.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema", {})
            if "$ref" in schema:
                names.add(schema["$ref"].rsplit("/", 1)[-1])
    assert len(names) > 10, f"found only {sorted(names)}"
    return [models[name] for name in sorted(names)]


@pytest.mark.parametrize("model", request_bodies(), ids=lambda m: m.__name__)
def test_every_request_body_has_a_valid_example(model):
    examples = app.openapi()["components"]["schemas"][model.__name__].get("examples")
    assert examples, f"{model.__name__} has no example"
    for body in examples:
        model.model_validate(body)  # raises if the docs show a body the API would reject


def test_every_endpoint_has_a_summary_description_and_tag():
    spec = app.openapi()
    tags = {t["name"] for t in spec.get("tags", [])}
    for path, operations in spec["paths"].items():
        for method, op in operations.items():
            where = f"{method.upper()} {path}"
            # FastAPI makes a summary from the function name ("Set Role" from set_role) if none is given.
            summary = op["summary"]
            generated = summary == summary.title() and op["operationId"].startswith(summary.lower().replace(" ", "_") + "_")
            assert not generated, f"{where} needs a summary"
            assert op.get("description"), where
            assert op.get("tags") and set(op["tags"]) <= tags, where
