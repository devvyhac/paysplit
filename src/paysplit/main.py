"""FastAPI application factory, CORS, health checks, and API v1 router mount."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from paysplit.common.config import Settings, get_settings
from paysplit.common.db import create_db_engine, create_session_factory
from paysplit.common.errors import ServiceUnavailableError, register_exception_handlers
from paysplit.common.logging import configure_logging
from paysplit.common.middleware import RequestContextMiddleware
from paysplit.common.rate_limit import InMemoryRateLimiter
from paysplit.modules.auth.dependencies import public_route
from paysplit.modules.auth.router import admin_router
from paysplit.modules.auth.router import router as auth_router


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the PaySplit FastAPI application."""
    resolved_settings = settings or get_settings()
    configure_logging("DEBUG" if resolved_settings.DEBUG else "INFO")

    engine = create_db_engine(resolved_settings.DATABASE_URL)
    session_factory = create_session_factory(engine)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> Any:
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(
        title=resolved_settings.APP_NAME,
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.rate_limiter = InMemoryRateLimiter()

    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-ID"],
    )

    register_exception_handlers(app)

    @app.get("/health/live", tags=["Ops"], dependencies=[Depends(public_route)])
    def health_live() -> dict[str, str]:
        """Liveness probe."""
        return {"status": "ok"}

    @app.get("/health/ready", tags=["Ops"], dependencies=[Depends(public_route)])
    def health_ready(request: Request) -> dict[str, str]:
        """Readiness probe verifying PostgreSQL connectivity."""
        try:
            with request.app.state.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
        except SQLAlchemyError as exc:
            raise ServiceUnavailableError(
                code="DATABASE_UNAVAILABLE",
                message="Database readiness check failed.",
            ) from exc
        return {"status": "ready"}

    app.include_router(auth_router, prefix="/api/v1")
    app.include_router(admin_router, prefix="/api/v1")

    return app


def get_app() -> FastAPI:
    """Uvicorn factory entrypoint (`paysplit.main:get_app`)."""
    return create_app()
