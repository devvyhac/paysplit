"""The published OpenAPI document: documented errors, examples and the exported file (E13-S1).

FastAPI generates the routes and schemas. This adds what it cannot see: which error codes a
route can answer with, and request and response examples. Authentication and rate limit errors
are read from each route's dependencies; the rest are listed in `ERRORS`.

    uv run python -m paysplit.openapi    # rewrite openapi.json after changing the API
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute

from paysplit.common.errors import ErrorEnvelope

ROOT = Path(__file__).resolve().parents[2]
EXPORT_PATH = ROOT / "openapi.json"
# Recorded from a Postman collection run against the offline server, with secrets replaced.
EXAMPLES_PATH = Path(__file__).with_name("openapi_examples.json")

DESCRIPTION = """\
Salary splitting for Nigerian users. All amounts are integers in kobo; percentages are basis
points (10000 = 100%).

**Authentication.** `POST /api/v1/auth/login` returns an access token. Send it as
`Authorization: Bearer <token>`.

**Errors** share one envelope: `{"error": {"code", "message", "details", "request_id"}}`.
Branch on `error.code`. `429` also sends `Retry-After`.

**Idempotency.** Routes that move money require an `Idempotency-Key` header. Repeating a request
with the same key does not repeat its effect.

**Webhooks** are called by the providers, not by clients, and are verified by signature.
"""

_PROVIDER = {502: "PAYMENT_PROVIDER_ERROR", 503: "PAYMENT_PROVIDER_NOT_CONFIGURED"}
_KYC_PROVIDER = {
    429: "RATE_LIMIT_EXCEEDED",
    502: "KYC_PROVIDER_ERROR",
    503: "KYC_PROVIDER_UNAVAILABLE KYC_PROVIDER_NOT_CONFIGURED",
    504: "KYC_PROVIDER_TIMEOUT",
}
_ELIGIBILITY = "ACCOUNT_INACTIVE KYC_REQUIRED"
_BANK_ACCOUNT = {400: "UNKNOWN_BANK INVALID_BANK_ACCOUNT", **_PROVIDER}
_ACTIVATION = {
    403: _ELIGIBILITY,
    404: "SPLIT_RULE_NOT_FOUND WALLET_NOT_FOUND BENEFICIARY_NOT_FOUND",
    409: "INVALID_RULE_TRANSITION RULES_OVER_ALLOCATED RULE_ALREADY_EXISTS_FOR_DESTINATION",
}
_RULE_DESTINATION = {
    404: "WALLET_NOT_FOUND BENEFICIARY_NOT_FOUND",
    409: "RULE_ALREADY_EXISTS_FOR_DESTINATION",
}
_TRANSFER_WEBHOOK = {
    400: "INVALID_WEBHOOK_PAYLOAD INVALID_TRANSFER_EVENT",
    401: "INVALID_WEBHOOK_SIGNATURE TRANSFER_WEBHOOK_DISABLED",
    409: "ILLEGAL_TRANSFER_TRANSITION",
    503: "PAYMENT_PROVIDER_UNAVAILABLE",
}

# "METHOD path" (without /api/v1) to {status: "CODE CODE"}.
ERRORS: dict[str, dict[int, str]] = {
    "GET /health/ready": {503: "DATABASE_UNAVAILABLE"},
    "POST /auth/verify-email": {400: "INVALID_OR_EXPIRED_TOKEN"},
    "POST /auth/verify-email-otp": {400: "INVALID_OR_EXPIRED_CODE INVALID_OR_EXPIRED_TOKEN"},
    "POST /auth/login": {401: "INVALID_CREDENTIALS EMAIL_NOT_VERIFIED"},
    "POST /auth/refresh": {401: "INVALID_REFRESH_TOKEN EXPIRED_REFRESH_TOKEN REFRESH_TOKEN_REUSED"},
    "POST /auth/reset-password": {400: "INVALID_OR_EXPIRED_TOKEN"},
    "POST /auth/change-password": {400: "INVALID_CURRENT_PASSWORD"},
    "PATCH /me": {422: "COUNTRY_REQUIRED INVALID_PHONE"},
    "PUT /me/profile": {409: "PROFILE_CONFLICT"},
    "PUT /me/expected-salary-day": {422: "PROFILE_REQUIRED"},
    "POST /me/close-account": {
        400: "INVALID_CURRENT_PASSWORD",
        403: "ADMIN_CLOSURE_NOT_ALLOWED",
        409: "ACCOUNT_CLOSURE_BLOCKED",
    },
    "POST /kyc/start": {
        **_KYC_PROVIDER,
        400: "KYC_VERIFICATION_FAILED",
        409: "KYC_ALREADY_APPROVED KYC_IN_PROGRESS KYC_DUPLICATE_REFERENCE",
        422: "PROFILE_REQUIRED UNSUPPORTED_COUNTRY UNSUPPORTED_ID_TYPE KYC_INVALID_SELFIE",
    },
    "POST /kyc/submit-code": {
        **_KYC_PROVIDER,
        400: "KYC_CHALLENGE_FAILED KYC_INVALID_STATE",
        404: "KYC_NOT_FOUND",
        409: "KYC_ALREADY_APPROVED KYC_CODE_NOT_REQUIRED",
    },
    "POST /kyc/liveness": {
        **_KYC_PROVIDER,
        400: "KYC_INVALID_STATE",
        404: "KYC_NOT_FOUND",
        409: "KYC_ALREADY_APPROVED KYC_IDENTITY_NOT_PASSED KYC_RESTART_REQUIRED",
        422: "KYC_INVALID_SELFIE",
    },
    "GET /salary-account": {404: "COLLECTION_ACCOUNT_NOT_FOUND"},
    "GET /salary-account/balance": {404: "COLLECTION_ACCOUNT_NOT_FOUND"},
    "POST /salary-account": {
        403: _ELIGIBILITY,
        409: "PROVISIONING_IN_PROGRESS PROVISIONING_OUTCOME_UNKNOWN",
        502: "PAYMENT_PROVIDER_ERROR",
        503: "PAYMENT_PROVIDER_NOT_CONFIGURED SIMULATOR_ACCOUNT_UNAVAILABLE",
    },
    "GET /salary-payments/{payment_id}": {404: "SALARY_PAYMENT_NOT_FOUND"},
    "GET /wallets": {400: "INVALID_CURSOR"},
    "GET /wallets/{wallet_id}": {404: "WALLET_NOT_FOUND"},
    "PATCH /wallets/{wallet_id}": {404: "WALLET_NOT_FOUND"},
    "DELETE /wallets/{wallet_id}": {
        404: "WALLET_NOT_FOUND",
        409: "WALLET_HAS_FUNDS WALLET_HAS_PENDING_ACTIVITY",
    },
    "POST /wallets/{wallet_id}/move-to-salary": {
        400: "INSUFFICIENT_FUNDS",
        403: f"{_ELIGIBILITY} TIER_LIMIT_EXCEEDED",
        404: "WALLET_NOT_FOUND",
        409: "IDEMPOTENCY_CONFLICT SALARY_ACCOUNT_UNAVAILABLE",
    },
    "GET /banks": _PROVIDER,
    "POST /beneficiaries/resolve": {400: "INVALID_BANK_ACCOUNT", **_PROVIDER},
    "GET /beneficiaries": {400: "INVALID_CURSOR"},
    "POST /beneficiaries": _BANK_ACCOUNT,
    "GET /beneficiaries/{beneficiary_id}": {404: "BENEFICIARY_NOT_FOUND"},
    "PATCH /beneficiaries/{beneficiary_id}": {**_BANK_ACCOUNT, 404: "BENEFICIARY_NOT_FOUND"},
    "DELETE /beneficiaries/{beneficiary_id}": {404: "BENEFICIARY_NOT_FOUND"},
    "POST /rules": _RULE_DESTINATION,
    "GET /rules/{rule_id}": {404: "SPLIT_RULE_NOT_FOUND"},
    "GET /rules/{rule_id}/executions": {404: "SPLIT_RULE_NOT_FOUND"},
    "PATCH /rules/{rule_id}": {
        404: "SPLIT_RULE_NOT_FOUND WALLET_NOT_FOUND BENEFICIARY_NOT_FOUND",
        409: "RULES_OVER_ALLOCATED RULE_ALREADY_EXISTS_FOR_DESTINATION",
    },
    "DELETE /rules/{rule_id}": {404: "SPLIT_RULE_NOT_FOUND"},
    "POST /rules/{rule_id}/activate": _ACTIVATION,
    "POST /rules/{rule_id}/resume": _ACTIVATION,
    "POST /rules/{rule_id}/pause": {
        404: "SPLIT_RULE_NOT_FOUND",
        409: "INVALID_RULE_TRANSITION",
    },
    "GET /splits/{execution_id}": {404: "SPLIT_EXECUTION_NOT_FOUND"},
    "POST /splits/preview": {
        404: "SALARY_PAYMENT_NOT_FOUND",
        409: "UNCONFIRMED_PAYMENT ALREADY_EXECUTED OLDER_PAYMENT_FIRST NO_UNSPLIT_PAYMENT",
    },
    "POST /splits/run-now": {
        400: "INVALID_RUN_REQUEST",
        403: _ELIGIBILITY,
        404: "SALARY_PAYMENT_NOT_FOUND",
        409: (
            "CONFIRMATION_REQUIRED UNCONFIRMED_PAYMENT ALREADY_EXECUTED OLDER_PAYMENT_FIRST "
            "IDEMPOTENCY_CONFLICT PREVIEW_STALE NO_ALLOCATIONS PAYOUT_PROVIDER_UNAVAILABLE "
            "FUNDING_MODE_MISMATCH"
        ),
    },
    "POST /splits/{execution_id}/retry-failed": {
        403: f"{_ELIGIBILITY} TIER_LIMIT_EXCEEDED",
        404: "SPLIT_EXECUTION_NOT_FOUND",
        409: (
            "NOTHING_TO_RETRY BENEFICIARY_REMOVED INSUFFICIENT_BALANCE "
            "PAYOUT_PROVIDER_UNAVAILABLE FUNDING_MODE_MISMATCH"
        ),
    },
    "GET /transactions": {400: "INVALID_DATE_RANGE"},
    "GET /transactions/statement": {400: "INVALID_DATE_RANGE STATEMENT_PERIOD_TOO_LARGE"},
    "GET /transactions/{transaction_id}": {404: "TRANSACTION_NOT_FOUND"},
    "GET /transactions/{transaction_id}/receipt": {
        404: "TRANSACTION_NOT_FOUND",
        409: "RECEIPT_NOT_AVAILABLE",
    },
    "POST /notifications/{notification_id}/read": {404: "NOTIFICATION_NOT_FOUND"},
    "GET /admin/users": {400: "INVALID_CURSOR"},
    "GET /admin/users/{user_id}": {404: "USER_NOT_FOUND"},
    "GET /admin/salary-payments": {400: "INVALID_CURSOR"},
    "GET /admin/audit-logs": {400: "INVALID_CURSOR"},
    "GET /admin/reconciliation": {400: "INVALID_PERIOD PERIOD_TOO_LONG"},
    "GET /admin/simulated-pay-ins/customers/{customer_id}": {404: "SIMULATOR_CUSTOMER_NOT_FOUND"},
    "POST /admin/simulated-pay-ins": {
        404: "SIMULATOR_CUSTOMER_NOT_FOUND",
        409: "SIMULATOR_IDEMPOTENCY_CONFLICT SIMULATOR_PROVIDER_CHANGED",
        **_PROVIDER,
    },
    "GET /admin/simulated-pay-ins/{reference}": {404: "SIMULATED_PAY_IN_NOT_FOUND"},
    "POST /admin/simulated-pay-ins/{reference}/replay": {
        404: "SIMULATED_PAY_IN_NOT_FOUND",
        409: "SIMULATOR_PROVIDER_CHANGED",
        **_PROVIDER,
    },
    "POST /webhooks/kyc": {
        400: "INVALID_WEBHOOK_PAYLOAD",
        401: "INVALID_WEBHOOK_SIGNATURE",
        503: "KYC_PROVIDER_UNAVAILABLE",
    },
    "POST /webhooks/payments": {
        **_TRANSFER_WEBHOOK,
        400: "INVALID_WEBHOOK_PAYLOAD INVALID_TRANSFER_EVENT TRANSACTION_VERIFICATION_FAILED",
        401: "INVALID_WEBHOOK_SIGNATURE TRANSFER_WEBHOOK_DISABLED FUNDING_MODE_MISMATCH",
    },
    "POST /webhooks/transfers": _TRANSFER_WEBHOOK,
}

NOTES = {
    "POST /webhooks/kyc": (
        "Called by Didit. The raw body is signed with the webhook secret; send the signature in "
        "`X-Signature-V2` (or `X-Signature`). A repeated event answers `duplicate: true` and "
        "changes nothing."
    ),
    "POST /webhooks/payments": (
        "Called by Paystack, which allows one webhook URL: this one. `x-paystack-signature` is "
        "the HMAC-SHA512 of the raw body. Handles `charge.success` pay-ins and `transfer.*` "
        "outcomes. A repeated event credits nothing."
    ),
    "POST /webhooks/transfers": (
        "The `transfer.*` handling of `/webhooks/payments` on its own: same signature and "
        "deduplication."
    ),
}

_FILES = {
    "/api/v1/transactions/statement": ("text/csv", "application/pdf"),
    "/api/v1/transactions/{transaction_id}/receipt": ("application/pdf",),
}

_DEPENDENCY_ERRORS = {
    "current_user": {401: "MISSING_TOKEN INVALID_TOKEN"},
    "current_split_user": {401: "MISSING_TOKEN INVALID_TOKEN"},
    "require_verified_email": {403: "EMAIL_NOT_VERIFIED"},
    "require_verified_split_email": {403: "EMAIL_NOT_VERIFIED"},
    "require_admin": {403: "ADMIN_REQUIRED"},
    "require_simulator": {404: "SIMULATOR_DISABLED"},
    # The closure returned by common.rate_limit.rate_limit.
    "rate_limit.<locals>._dependency": {429: "RATE_LIMIT_EXCEEDED"},
}
# Limited inside the handler, where no dependency shows it.
_ALSO_RATE_LIMITED = {"GET /me/export"}


def api_routes(app: FastAPI) -> list[Any]:
    """Every APIRoute, including those held by included routers."""
    found: list[Any] = []
    for route in app.routes:
        if isinstance(route, APIRoute):
            found.append(route)
        elif hasattr(route, "effective_candidates"):
            found.extend(route.effective_candidates())
    return found


def _dependency_names(dependant: Any) -> set[str]:
    names: set[str] = set()
    if getattr(dependant, "call", None) is not None:
        names.add(getattr(dependant.call, "__qualname__", ""))
    for sub in dependant.dependencies:
        names |= _dependency_names(sub)
    return names


def _short(method: str, path: str) -> str:
    return f"{method.upper()} {path.removeprefix('/api/v1')}"


def _error_codes(
    key: str, dependencies: set[str], operation: dict[str, Any]
) -> dict[int, list[str]]:
    found: dict[int, list[str]] = {}

    def add(errors: dict[int, str]) -> None:
        for status, codes in errors.items():
            known = found.setdefault(status, [])
            known.extend(c for c in codes.split() if c not in known)

    if "422" in operation["responses"]:
        add({422: "VALIDATION_ERROR"})
    for name in sorted(dependencies):
        add(_DEPENDENCY_ERRORS.get(name, {}))
    if key in _ALSO_RATE_LIMITED:
        add({429: "RATE_LIMIT_EXCEEDED"})
    add(ERRORS.get(key, {}))
    if key.split()[0] in {"POST", "PUT", "PATCH"}:
        add({413: "REQUEST_TOO_LARGE"})
    return found


def _error_response(codes: list[str]) -> dict[str, Any]:
    examples = {
        code: {
            "value": {
                "error": {
                    "code": code,
                    "message": "Human-readable explanation.",
                    "details": {},
                    "request_id": "00000000-0000-0000-0000-000000000000",
                }
            }
        }
        for code in codes
    }
    return {
        "description": ", ".join(codes),
        "content": {
            "application/json": {
                "schema": {"$ref": "#/components/schemas/ErrorEnvelope"},
                "examples": examples,
            }
        },
    }


def build_schema(app: FastAPI) -> dict[str, Any]:
    schema = get_openapi(
        title=app.title, version=app.version, description=DESCRIPTION, routes=app.routes
    )
    components = schema.setdefault("components", {}).setdefault("schemas", {})
    envelope = ErrorEnvelope.model_json_schema(ref_template="#/components/schemas/{model}")
    components.update(envelope.pop("$defs", {}))
    components["ErrorEnvelope"] = envelope
    examples = json.loads(EXAMPLES_PATH.read_text(encoding="utf-8"))

    for route in api_routes(app):
        dependencies = _dependency_names(route.dependant)
        for method in route.methods:
            operation = schema["paths"].get(route.path, {}).get(method.lower())
            if operation is None:
                continue
            key = _short(method, route.path)
            if key in NOTES:
                operation["description"] = NOTES[key]
            for status, codes in _error_codes(key, dependencies, operation).items():
                # Replaces FastAPI's 422 schema, which is not what this API sends.
                operation["responses"][str(status)] = _error_response(codes)

            example = examples.get(f"{method} {route.path}", {})
            if "request" in example and "requestBody" in operation:
                operation["requestBody"]["content"]["application/json"]["example"] = example[
                    "request"
                ]
            if "response" in example:
                success = operation["responses"].get(example["status"])
                # A route that can answer 200 or 201 declares only one of them.
                if success is None:
                    success = operation["responses"]["200"]
                success["content"]["application/json"]["example"] = example["response"]
            if route.path in _FILES:
                operation["responses"]["200"]["content"] = {
                    media: {"schema": {"type": "string", "format": "binary"}}
                    for media in _FILES[route.path]
                }

    for name in ("HTTPValidationError", "ValidationError"):
        components.pop(name, None)
    return schema


def install(app: FastAPI) -> None:
    """Serve the curated document at /openapi.json and /docs."""

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            app.openapi_schema = build_schema(app)
        return app.openapi_schema

    app.openapi = openapi  # type: ignore[method-assign]


def export_text() -> str:
    """The document as committed in openapi.json. Needs no environment, database or provider."""
    from paysplit.common.config import Settings
    from paysplit.main import create_app

    settings = Settings(
        _env_file=None,
        APP_ENV="test",
        APP_NAME="PaySplit API",
        DATABASE_URL="postgresql+psycopg://unused@127.0.0.1:1/unused",
        JWT_SECRET="x" * 32,
        PII_ENCRYPTION_KEY=base64.urlsafe_b64encode(b"openapi-export-placeholder-only!").decode(),
        BREVO_API_KEY="unused",
        SENTRY_DSN="",
    )  # type: ignore[call-arg]
    return json.dumps(create_app(settings).openapi(), indent=2, sort_keys=True) + "\n"


if __name__ == "__main__":
    EXPORT_PATH.write_text(export_text(), encoding="utf-8")
    print(f"Wrote {EXPORT_PATH}")
