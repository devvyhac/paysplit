"""The published OpenAPI document matches the app and openapi.json (E13-S1)."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter
from tests.conftest import make_test_settings

from paysplit import openapi
from paysplit.main import create_app


@pytest.fixture(scope="module")
def app() -> Iterator[Any]:
    application = create_app(make_test_settings(APP_NAME="PaySplit API"))
    yield application
    application.state.engine.dispose()


def _operations(app: Any) -> dict[str, dict[str, Any]]:
    return {
        f"{method.upper()} {path}": operation
        for path, methods in app.openapi()["paths"].items()
        for method, operation in methods.items()
    }


def test_exported_file_is_current(app: Any) -> None:
    committed = openapi.EXPORT_PATH.read_text(encoding="utf-8")
    assert committed == openapi.export_text(), "Run: uv run python -m paysplit.openapi"


def test_error_tables_name_real_routes_and_codes(app: Any) -> None:
    keys = {openapi._short(*key.split(" ", 1)) for key in _operations(app)}
    assert set(openapi.ERRORS) <= keys
    assert set(openapi.NOTES) <= keys

    source = "".join(
        path.read_text(encoding="utf-8")
        for path in Path(openapi.__file__).parent.rglob("*.py")
        if path.name != "openapi.py"
    )
    listed = {
        code
        for table in (*openapi.ERRORS.values(), *openapi._DEPENDENCY_ERRORS.values())
        for codes in table.values()
        for code in codes.split()
    }
    # FastAPI's own validation handler and the guard name these two.
    listed -= {"VALIDATION_ERROR", "REQUEST_TOO_LARGE"}
    assert {code for code in listed if not re.search(rf'"{code}"', source)} == set()


def test_errors_use_the_envelope_and_include_auth(app: Any) -> None:
    operations = _operations(app)
    for key, operation in operations.items():
        for status, response in operation["responses"].items():
            if status[0] in "45":
                schema = response["content"]["application/json"]["schema"]
                assert schema == {"$ref": "#/components/schemas/ErrorEnvelope"}, key
        if " /api/v1/admin/" in key:
            assert {"401", "403"} <= set(operation["responses"]), key

    assert (
        "RATE_LIMIT_EXCEEDED"
        in operations["POST /api/v1/auth/login"]["responses"]["429"]["description"]
    )
    run_now = operations["POST /api/v1/splits/run-now"]
    assert "EMAIL_NOT_VERIFIED" in run_now["responses"]["403"]["description"]
    assert "Idempotency-Key" in {p["name"] for p in run_now["parameters"]}


def test_examples_cover_the_api_and_match_the_models(app: Any) -> None:
    examples = json.loads(openapi.EXAMPLES_PATH.read_text(encoding="utf-8"))
    operations = _operations(app)
    assert set(examples) <= set(operations)
    without = set(operations) - set(examples)
    # CSV and PDF downloads have no JSON example.
    assert without == {
        "GET /api/v1/transactions/statement",
        "GET /api/v1/transactions/{transaction_id}/receipt",
    }

    for route in openapi.api_routes(app):
        for method in route.methods:
            example = examples.get(f"{method} {route.path}")
            if example is None:
                continue
            if route.dependant.body_params:
                model = route.dependant.body_params[0].field_info.annotation
                TypeAdapter(model).validate_python(example["request"], strict=False)
            if route.response_model is not None:
                TypeAdapter(route.response_model).validate_python(example["response"])
