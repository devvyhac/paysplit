"""FastAPI router for /api/v1/kyc/* endpoints (E01-REQ-05, E01-REQ-08)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session, sessionmaker

from paysplit.adapters.verification.router import VerificationRouter
from paysplit.common.config import Settings
from paysplit.common.db import get_db
from paysplit.common.rate_limit import enforce_rate_limit
from paysplit.modules.auth.dependencies import require_verified_email
from paysplit.modules.auth.models import User
from paysplit.modules.kyc import service
from paysplit.modules.kyc.schemas import (
    KycStatusResponse,
    LivenessRequest,
    StartKycRequest,
    SubmitCodeRequest,
)

router = APIRouter(prefix="/kyc", tags=["KYC"])


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _settings(request: Request) -> Settings:
    return request.app.state.settings  # type: ignore[no-any-return]


def _session_factory(request: Request) -> sessionmaker[Session]:
    return request.app.state.session_factory  # type: ignore[no-any-return]


def _verification_router(request: Request) -> VerificationRouter:
    return request.app.state.verification_router  # type: ignore[no-any-return]


def _limit_provider_calls(request: Request, user: User = Depends(require_verified_email)) -> None:
    """These routes cost a paid provider call: one shared allowance per user, not per address."""
    enforce_rate_limit(
        request,
        f"kyc:{user.id}",
        max_attr="RATE_LIMIT_KYC_MAX",
        window_attr="RATE_LIMIT_KYC_WINDOW_SECONDS",
    )


_PAID = [Depends(_limit_provider_calls)]


@router.post("/start", response_model=KycStatusResponse, dependencies=_PAID)
def start_kyc(
    payload: StartKycRequest,
    request: Request,
    user: User = Depends(require_verified_email),
    db: Session = Depends(get_db),
) -> KycStatusResponse:
    """Start BVN or NIN identity verification via the country-routed provider."""
    db.expunge(user)
    db.rollback()
    return service.start_kyc(
        _session_factory(request),
        settings=_settings(request),
        verification_router=_verification_router(request),
        user=user,
        payload=payload,
        ip_address=_client_ip(request),
    )


@router.post("/submit-code", response_model=KycStatusResponse, dependencies=_PAID)
def submit_code(
    payload: SubmitCodeRequest,
    request: Request,
    user: User = Depends(require_verified_email),
    db: Session = Depends(get_db),
) -> KycStatusResponse:
    """Submit an OTP/challenge code when required by the verification provider."""
    db.expunge(user)
    db.rollback()
    return service.submit_code(
        _session_factory(request),
        verification_router=_verification_router(request),
        user=user,
        payload=payload,
        ip_address=_client_ip(request),
    )


@router.post("/liveness", response_model=KycStatusResponse, dependencies=_PAID)
def start_liveness(
    payload: LivenessRequest,
    request: Request,
    user: User = Depends(require_verified_email),
    db: Session = Depends(get_db),
) -> KycStatusResponse:
    """Submit selfie/liveness verification after identity step passes."""
    db.expunge(user)
    db.rollback()
    return service.start_liveness(
        _session_factory(request),
        verification_router=_verification_router(request),
        user=user,
        payload=payload,
        ip_address=_client_ip(request),
    )


@router.get("/status", response_model=KycStatusResponse)
def get_kyc_status(
    user: User = Depends(require_verified_email),
    session: Session = Depends(get_db),
) -> KycStatusResponse:
    """Return masked KYC status and next_action for onboarding resumption."""
    return service.get_status(session, user=user)
