"""FastAPI routers for /api/v1/banks and /api/v1/beneficiaries (E03-REQ-02, E03-REQ-03)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session, sessionmaker

from paysplit.adapters.payment.port import PaymentProvider
from paysplit.common.config import Settings
from paysplit.common.db import get_db
from paysplit.modules.auth.dependencies import current_user, require_verified_email
from paysplit.modules.auth.models import User
from paysplit.modules.beneficiaries import service
from paysplit.modules.beneficiaries.schemas import (
    BankListResponse,
    BeneficiaryCreateRequest,
    BeneficiaryListResponse,
    BeneficiaryResolveRequest,
    BeneficiaryResponse,
    BeneficiaryUpdateRequest,
    ResolvedAccountResponse,
)

banks_router = APIRouter(prefix="/banks", tags=["Banks"])
beneficiaries_router = APIRouter(prefix="/beneficiaries", tags=["Beneficiaries"])


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _session_factory(request: Request) -> sessionmaker[Session]:
    return request.app.state.session_factory  # type: ignore[no-any-return]


def _payment_provider(request: Request) -> PaymentProvider:
    return request.app.state.payment_provider  # type: ignore[no-any-return]


def _settings(request: Request) -> Settings:
    return request.app.state.settings  # type: ignore[no-any-return]


@banks_router.get("", response_model=BankListResponse)
def list_banks(
    request: Request,
    country: str = Query(default="nigeria", min_length=2, max_length=64),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> BankListResponse:
    """List supported Nigerian banks via PaymentProvider (15-min TTL cache)."""
    db.expunge(user)
    db.rollback()
    return service.list_banks(
        payment_provider=_payment_provider(request),
        country=country,
    )


@beneficiaries_router.post("/resolve", response_model=ResolvedAccountResponse)
def resolve_beneficiary_account(
    request: Request,
    payload: BeneficiaryResolveRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> ResolvedAccountResponse:
    """Resolve a bank account number and bank code to the account holder's name."""
    db.expunge(user)
    db.rollback()
    return service.resolve_beneficiary_account(
        payment_provider=_payment_provider(request),
        payload=payload,
    )


@beneficiaries_router.post(
    "",
    response_model=BeneficiaryResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_beneficiary(
    request: Request,
    payload: BeneficiaryCreateRequest,
    user: User = Depends(require_verified_email),
    db: Session = Depends(get_db),
) -> BeneficiaryResponse:
    """Resolve, encrypt, and save a new external bank beneficiary."""
    db.expunge(user)
    db.rollback()
    return service.create_beneficiary(
        _session_factory(request),
        payment_provider=_payment_provider(request),
        settings=_settings(request),
        user=user,
        payload=payload,
        ip_address=_client_ip(request),
    )


@beneficiaries_router.get("", response_model=BeneficiaryListResponse)
def list_beneficiaries(
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None),
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> BeneficiaryListResponse:
    """List the authenticated user's non-removed beneficiaries."""
    return service.list_beneficiaries(session, user=user, limit=limit, cursor=cursor)


@beneficiaries_router.get("/{beneficiary_id}", response_model=BeneficiaryResponse)
def get_beneficiary(
    beneficiary_id: uuid.UUID,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> BeneficiaryResponse:
    """Fetch a single beneficiary owned by the authenticated user."""
    return service.get_beneficiary(session, user=user, beneficiary_id=beneficiary_id)


@beneficiaries_router.patch("/{beneficiary_id}", response_model=BeneficiaryResponse)
def update_beneficiary(
    request: Request,
    beneficiary_id: uuid.UUID,
    payload: BeneficiaryUpdateRequest,
    user: User = Depends(require_verified_email),
    db: Session = Depends(get_db),
) -> BeneficiaryResponse:
    """Update a beneficiary; re-resolves via Flutterwave if bank_code or account_number changes."""
    db.expunge(user)
    db.rollback()
    return service.update_beneficiary(
        _session_factory(request),
        payment_provider=_payment_provider(request),
        settings=_settings(request),
        user=user,
        beneficiary_id=beneficiary_id,
        payload=payload,
        ip_address=_client_ip(request),
    )


@beneficiaries_router.delete("/{beneficiary_id}", response_model=BeneficiaryResponse)
def remove_beneficiary(
    request: Request,
    beneficiary_id: uuid.UUID,
    user: User = Depends(require_verified_email),
    session: Session = Depends(get_db),
) -> BeneficiaryResponse:
    """Soft-remove a beneficiary."""
    return service.remove_beneficiary(
        session,
        user=user,
        beneficiary_id=beneficiary_id,
        ip_address=_client_ip(request),
    )
