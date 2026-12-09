"""FastAPI router for /api/v1/wallets endpoints (E03-REQ-01)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, Query, Request, status
from sqlalchemy.orm import Session

from paysplit.common.db import get_db
from paysplit.modules.auth.dependencies import current_user, require_verified_email
from paysplit.modules.auth.models import User
from paysplit.modules.wallets import service
from paysplit.modules.wallets.schemas import (
    WalletCreateRequest,
    WalletListResponse,
    WalletResponse,
    WalletToSalaryRequest,
    WalletToSalaryResponse,
    WalletUpdateRequest,
)

router = APIRouter(prefix="/wallets", tags=["Wallets"])


@router.post("/{wallet_id}/move-to-salary", response_model=WalletToSalaryResponse)
def move_to_salary(
    wallet_id: uuid.UUID,
    payload: WalletToSalaryRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=1, max_length=128),
    user: User = Depends(require_verified_email),
    session: Session = Depends(get_db),
) -> WalletToSalaryResponse:
    """Move available wallet funds to salary once, without provider dispatch."""
    return service.move_wallet_to_salary(
        session,
        user=user,
        wallet_id=wallet_id,
        amount_kobo=payload.amount_kobo,
        idempotency_key=idempotency_key,
    )


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.post("", response_model=WalletResponse, status_code=status.HTTP_201_CREATED)
def create_wallet(
    request: Request,
    payload: WalletCreateRequest,
    user: User = Depends(require_verified_email),
    session: Session = Depends(get_db),
) -> WalletResponse:
    """Create a new internal savings wallet backed by a zero-balance ledger account."""
    return service.create_wallet(
        session,
        user=user,
        payload=payload,
        ip_address=_client_ip(request),
    )


@router.get("", response_model=WalletListResponse)
def list_wallets(
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None),
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> WalletListResponse:
    """List the authenticated user's non-archived wallets."""
    return service.list_wallets(session, user=user, limit=limit, cursor=cursor)


@router.get("/{wallet_id}", response_model=WalletResponse)
def get_wallet(
    wallet_id: uuid.UUID,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> WalletResponse:
    """Fetch a single wallet owned by the authenticated user."""
    return service.get_wallet(session, user=user, wallet_id=wallet_id)


@router.patch("/{wallet_id}", response_model=WalletResponse)
def update_wallet(
    request: Request,
    wallet_id: uuid.UUID,
    payload: WalletUpdateRequest,
    user: User = Depends(require_verified_email),
    session: Session = Depends(get_db),
) -> WalletResponse:
    """Update a wallet's metadata or savings target."""
    return service.update_wallet(
        session,
        user=user,
        wallet_id=wallet_id,
        payload=payload,
        ip_address=_client_ip(request),
    )


@router.delete("/{wallet_id}", response_model=WalletResponse)
def archive_wallet(
    request: Request,
    wallet_id: uuid.UUID,
    user: User = Depends(require_verified_email),
    session: Session = Depends(get_db),
) -> WalletResponse:
    """Soft-archive an empty wallet with no pending split activity."""
    return service.archive_wallet(
        session,
        user=user,
        wallet_id=wallet_id,
        ip_address=_client_ip(request),
    )
