"""FastAPI application factory, CORS, health checks, and API v1 router mount."""

from __future__ import annotations

import threading
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from paysplit.adapters.email.brevo import BrevoEmailProvider
from paysplit.adapters.payment.paystack import PaystackPaymentAdapter
from paysplit.adapters.payment.simulator import SimulatedPaymentAdapter
from paysplit.adapters.verification.didit import DiditVerificationAdapter
from paysplit.adapters.verification.router import VerificationRouter
from paysplit.common.config import Settings, get_settings
from paysplit.common.db import create_db_engine, create_session_factory
from paysplit.common.errors import ServiceUnavailableError, register_exception_handlers
from paysplit.common.logging import configure_logging
from paysplit.common.middleware import RequestContextMiddleware
from paysplit.common.rate_limit import InMemoryRateLimiter
from paysplit.modules.admin.router import router as admin_inspection_router
from paysplit.modules.auth.dependencies import public_route
from paysplit.modules.auth.router import admin_router
from paysplit.modules.auth.router import router as auth_router
from paysplit.modules.beneficiaries.router import banks_router, beneficiaries_router
from paysplit.modules.collection_accounts.router import router as collection_accounts_router
from paysplit.modules.dashboard.router import router as dashboard_router
from paysplit.modules.kyc.router import router as kyc_router
from paysplit.modules.notifications.router import router as notifications_router
from paysplit.modules.rules.router import router as rules_router
from paysplit.modules.salary.simulator_router import router as simulated_pay_ins_router
from paysplit.modules.splits.router import router as splits_router
from paysplit.modules.transactions.router import router as transactions_router
from paysplit.modules.users.router import router as users_router
from paysplit.modules.wallets.router import router as wallets_router
from paysplit.modules.webhooks.router import router as webhooks_router
from paysplit.worker import build_transfer_provider, run_forever


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the PaySplit FastAPI application."""
    resolved_settings = settings or get_settings()
    configure_logging("DEBUG" if resolved_settings.DEBUG else "INFO")

    engine = create_db_engine(resolved_settings.DATABASE_URL)
    session_factory = create_session_factory(engine)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> Any:
        if resolved_settings.APP_ENV != "test":
            with session_factory() as startup_session:
                from paysplit.modules.splits.models import FundingMode

                db_mode = startup_session.get(FundingMode, 1)
                if db_mode is None:
                    raise RuntimeError("Database funding mode is not initialized")
                actual_mode = db_mode.mode
                if actual_mode != resolved_settings.PAYOUT_FUNDING_MODE:
                    raise RuntimeError("PAYOUT_FUNDING_MODE does not match database funding mode")
        stop_event = threading.Event()
        worker_thread: threading.Thread | None = None
        if resolved_settings.RUN_EMBEDDED_WORKER and resolved_settings.APP_ENV != "test":
            email_provider = BrevoEmailProvider(
                api_key=resolved_settings.BREVO_API_KEY,
                default_from=resolved_settings.EMAIL_FROM,
            )
            worker_thread = threading.Thread(
                target=run_forever,
                args=(session_factory, email_provider),
                kwargs={
                    "min_poll_seconds": resolved_settings.WORKER_POLL_MIN_SECONDS,
                    "max_poll_seconds": resolved_settings.WORKER_POLL_MAX_SECONDS,
                    "max_attempts": resolved_settings.WORKER_MAX_ATTEMPTS,
                    "stop_event": stop_event,
                    "simulator_enabled": (
                        resolved_settings.payment_simulator_enabled
                        and resolved_settings.PAYOUT_FUNDING_MODE == "simulator"
                    ),
                    "transfer_provider": build_transfer_provider(resolved_settings),
                    "reconcile_interval_seconds": (
                        resolved_settings.RECONCILIATION_INTERVAL_SECONDS
                    ),
                    "job_lease_seconds": resolved_settings.WORKER_JOB_LEASE_SECONDS,
                },
                name="paysplit-outbox-worker",
                daemon=True,
            )
            worker_thread.start()
        try:
            yield
        finally:
            stop_event.set()
            if worker_thread is not None:
                worker_thread.join(timeout=5.0)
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
    didit_adapter = DiditVerificationAdapter(
        api_key=resolved_settings.DIDIT_API_KEY,
        webhook_secret=resolved_settings.DIDIT_WEBHOOK_SECRET,
        base_url=resolved_settings.DIDIT_BASE_URL,
        workflow_id=resolved_settings.DIDIT_WORKFLOW_ID,
        timeout_seconds=resolved_settings.DIDIT_TIMEOUT_SECONDS,
    )
    app.state.verification_router = VerificationRouter({"NG": didit_adapter})
    if resolved_settings.payment_simulator_enabled:
        app.state.payment_provider = SimulatedPaymentAdapter()
    else:
        app.state.payment_provider = PaystackPaymentAdapter(
            secret_key=resolved_settings.PAYSTACK_SECRET_KEY,
            webhook_secret=resolved_settings.PAYSTACK_WEBHOOK_SECRET,
            base_url=resolved_settings.PAYSTACK_BASE_URL,
            timeout_seconds=resolved_settings.PAYSTACK_TIMEOUT_SECONDS,
            preferred_bank=resolved_settings.PAYSTACK_DVA_PREFERRED_BANK,
            app_env=resolved_settings.APP_ENV,
            # Sandbox only: test keys have a tiny daily quota for live account lookups.
            resolve_accounts_locally=(
                resolved_settings.APP_ENV != "production"
                and resolved_settings.PAYSTACK_SECRET_KEY.startswith("sk_test_")
            ),
        )

    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-ID"],
        expose_headers=["Retry-After"],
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
    app.include_router(admin_inspection_router, prefix="/api/v1")
    app.include_router(users_router, prefix="/api/v1")
    app.include_router(kyc_router, prefix="/api/v1")
    app.include_router(collection_accounts_router, prefix="/api/v1")
    app.include_router(rules_router, prefix="/api/v1")
    app.include_router(wallets_router, prefix="/api/v1")
    app.include_router(banks_router, prefix="/api/v1")
    app.include_router(beneficiaries_router, prefix="/api/v1")
    app.include_router(simulated_pay_ins_router, prefix="/api/v1")
    app.include_router(splits_router, prefix="/api/v1")
    app.include_router(transactions_router, prefix="/api/v1")
    app.include_router(dashboard_router, prefix="/api/v1")
    app.include_router(notifications_router, prefix="/api/v1")
    app.include_router(webhooks_router, prefix="/api/v1")

    return app


def get_app() -> FastAPI:
    """Uvicorn factory entrypoint (`paysplit.main:get_app`)."""
    return create_app()
