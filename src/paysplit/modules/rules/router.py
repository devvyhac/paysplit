"""FastAPI endpoints for split rule configuration and lifecycle."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from paysplit.common.db import get_db
from paysplit.common.errors import ErrorEnvelope
from paysplit.modules.auth.dependencies import current_user, require_verified_email
from paysplit.modules.auth.models import User
from paysplit.modules.rules import service
from paysplit.modules.rules.schemas import (
    RuleExecutionListResponse,
    SplitRuleCreateRequest,
    SplitRuleResponse,
    SplitRuleUpdateRequest,
)
from paysplit.modules.splits import service as split_service

ERROR_RESPONSE = {"model": ErrorEnvelope}
router = APIRouter(prefix="/rules", tags=["Split Rules"], responses={401: ERROR_RESPONSE})


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.post(
    "",
    response_model=SplitRuleResponse,
    status_code=status.HTTP_201_CREATED,
    responses={code: ERROR_RESPONSE for code in (403, 404, 409, 422)},
)
def create_rule(
    request: Request,
    payload: SplitRuleCreateRequest,
    user: User = Depends(require_verified_email),
    session: Session = Depends(get_db),
) -> SplitRuleResponse:
    return service.create_rule(session, user, payload, ip_address=_client_ip(request))


@router.get("", response_model=list[SplitRuleResponse])
def list_rules(
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> list[SplitRuleResponse]:
    return service.list_rules(session, user)


@router.get(
    "/{rule_id}",
    response_model=SplitRuleResponse,
    responses={code: ERROR_RESPONSE for code in (404, 422)},
)
def get_rule(
    rule_id: uuid.UUID,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> SplitRuleResponse:
    return service.get_rule(session, user, rule_id)


@router.get(
    "/{rule_id}/executions",
    response_model=RuleExecutionListResponse,
    responses={code: ERROR_RESPONSE for code in (403, 404, 422)},
)
def list_rule_executions(
    rule_id: uuid.UUID,
    user: User = Depends(require_verified_email),
    session: Session = Depends(get_db),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """List what each split run did for this rule, newest first, including after deletion."""
    return split_service.list_rule_executions(
        session, owner_id=user.id, rule_id=rule_id, limit=limit, offset=offset
    )


@router.patch(
    "/{rule_id}",
    response_model=SplitRuleResponse,
    responses={code: ERROR_RESPONSE for code in (403, 404, 409, 422)},
)
def update_rule(
    request: Request,
    rule_id: uuid.UUID,
    payload: SplitRuleUpdateRequest,
    user: User = Depends(require_verified_email),
    session: Session = Depends(get_db),
) -> SplitRuleResponse:
    return service.update_rule(session, user, rule_id, payload, ip_address=_client_ip(request))


@router.delete(
    "/{rule_id}",
    response_model=SplitRuleResponse,
    responses={code: ERROR_RESPONSE for code in (403, 404, 422)},
)
def delete_rule(
    request: Request,
    rule_id: uuid.UUID,
    user: User = Depends(require_verified_email),
    session: Session = Depends(get_db),
) -> SplitRuleResponse:
    return service.delete_rule(session, user, rule_id, ip_address=_client_ip(request))


@router.post(
    "/{rule_id}/activate",
    response_model=SplitRuleResponse,
    responses={code: ERROR_RESPONSE for code in (403, 404, 409, 422)},
)
def activate_rule(
    request: Request,
    rule_id: uuid.UUID,
    user: User = Depends(require_verified_email),
    session: Session = Depends(get_db),
) -> SplitRuleResponse:
    return service.transition_rule(
        session, user, rule_id, "activate", ip_address=_client_ip(request)
    )


@router.post(
    "/{rule_id}/pause",
    response_model=SplitRuleResponse,
    responses={code: ERROR_RESPONSE for code in (403, 404, 409, 422)},
)
def pause_rule(
    request: Request,
    rule_id: uuid.UUID,
    user: User = Depends(require_verified_email),
    session: Session = Depends(get_db),
) -> SplitRuleResponse:
    return service.transition_rule(session, user, rule_id, "pause", ip_address=_client_ip(request))


@router.post(
    "/{rule_id}/resume",
    response_model=SplitRuleResponse,
    responses={code: ERROR_RESPONSE for code in (403, 404, 409, 422)},
)
def resume_rule(
    request: Request,
    rule_id: uuid.UUID,
    user: User = Depends(require_verified_email),
    session: Session = Depends(get_db),
) -> SplitRuleResponse:
    return service.transition_rule(session, user, rule_id, "resume", ip_address=_client_ip(request))
