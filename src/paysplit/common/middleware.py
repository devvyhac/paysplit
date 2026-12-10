"""Request context, request_id, and security headers middleware (E12-S4)."""

from __future__ import annotations

import time
import uuid

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from paysplit.common.errors import error_response
from paysplit.common.logging import get_logger, set_request_id
from paysplit.common.security_headers import SECURITY_HEADERS

logger = get_logger(__name__)

MAX_BODY_BYTES = 1024 * 1024
# A selfie is up to 5,000,000 base64 characters (kyc/schemas.py), plus its JSON around it.
MAX_SELFIE_BODY_BYTES = 6 * 1024 * 1024
_SELFIE_PATHS = ("/api/v1/kyc/start", "/api/v1/kyc/liveness")


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Attach request_id, log request completion safely, and add security headers."""

    async def dispatch(
        self,
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        raw_id = request.headers.get("X-Request-ID")
        try:
            request_id = str(uuid.UUID(raw_id)) if raw_id else str(uuid.uuid4())
        except ValueError:
            request_id = str(uuid.uuid4())

        set_request_id(request_id)
        # Kept on the request for the handler of unexpected errors, which runs after the reset.
        request.state.request_id = request_id
        start = time.monotonic()
        try:
            response = await call_next(request)
        finally:
            duration_ms = round((time.monotonic() - start) * 1000, 2)
            logger.info(
                "http_request",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "duration_ms": duration_ms,
                },
            )
            set_request_id(None)

        response.headers["X-Request-ID"] = request_id
        for header_name, header_value in SECURITY_HEADERS.items():
            response.headers.setdefault(header_name, header_value)
        return response


class RequestGuardMiddleware:
    """Refuse oversized bodies and NUL bytes in the URL before anything handles them.

    The body is read here, up to the limit, because a chunked request announces no length.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if "\x00" in scope["path"] or b"%00" in scope.get("query_string", b""):
            response = error_response(
                status_code=422,
                code="VALIDATION_ERROR",
                message="The address must not contain a NUL character.",
            )
            await response(scope, receive, send)
            return

        limit = MAX_SELFIE_BODY_BYTES if scope["path"] in _SELFIE_PATHS else MAX_BODY_BYTES
        declared = dict(scope["headers"]).get(b"content-length", b"")
        too_large = declared.isdigit() and int(declared) > limit
        messages: list[Message] = []
        size = 0
        while not too_large:
            message = await receive()
            messages.append(message)
            size += len(message.get("body", b""))
            too_large = size > limit
            if not message.get("more_body", False):
                break
        if too_large:
            response = error_response(
                status_code=413,
                code="REQUEST_TOO_LARGE",
                message="The request body is too large.",
                details={"max_bytes": limit},
            )
            await response(scope, receive, send)
            return

        async def replay() -> Message:
            return messages.pop(0) if messages else await receive()

        await self.app(scope, replay, send)
