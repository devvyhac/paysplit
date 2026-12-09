"""Data export: the caller's own records only, masked, no secrets, rate limited and audited."""

from __future__ import annotations

import json

from sqlalchemy import select
from tests.integration.test_mock_transfers import _run_with_beneficiary
from tests.integration.test_money_event_emails import _Outbox, _work
from tests.integration.test_salary_collection import _auth_headers, _create_user
from tests.integration.test_split_execution import split_api  # noqa: F401

from paysplit.adapters.payment.simulator import SimulatedPaymentAdapter
from paysplit.common.security import decrypt_pii
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.auth.models import User
from paysplit.modules.beneficiaries.models import Beneficiary
from paysplit.modules.collection_accounts.models import CollectionAccount

URL = "/api/v1/me/export"


def _keys(value) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in _keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in _keys(v)}
    return set()


def test_export_is_owner_only_masked_and_audited(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, user, headers, settings = split_api
    _run_with_beneficiary(split_api, pg_session_factory, "export")
    _work(pg_session_factory, _Outbox(), SimulatedPaymentAdapter())

    response = client.get(URL, headers=headers)

    assert response.status_code == 200, response.text
    assert response.headers["content-disposition"].startswith(
        'attachment; filename="paysplit-export-'
    )
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["profile"]["id"] == str(user.id)
    assert len(body["accounts"]) == 1
    assert len(body["destinations"]["wallets"]) == 1
    assert len(body["destinations"]["beneficiaries"]) == 1
    assert len(body["rules"]) == 2
    history = client.get("/api/v1/transactions", headers=headers).json()
    assert {t["id"] for t in body["transactions"]} == {t["id"] for t in history["items"]}
    assert len(body["transactions"]) == history["total"] == 3

    with pg_session_factory() as session:
        account = session.scalar(select(CollectionAccount))
        beneficiary = session.scalar(select(Beneficiary))
        password_hash = session.get(User, user.id).password_hash
        number = decrypt_pii(beneficiary.account_number_encrypted, settings.PII_ENCRYPTION_KEY)
        secrets = [
            account.account_number,
            number,
            beneficiary.account_number_encrypted,
            password_hash,
        ]
        audit = session.scalars(
            select(AuditLog).where(AuditLog.action == "user.data_exported")
        ).one()
        assert (audit.actor_user_id, audit.target_id) == (user.id, str(user.id))
        assert audit.metadata_json["transactions"] == 3
    text = json.dumps(body)
    for secret in secrets:
        assert secret not in text
    assert body["accounts"][0]["account_number_masked"].endswith(account.account_number[-4:])
    assert body["destinations"]["beneficiaries"][0]["account_number_masked"] == (
        "******" + number[-4:]
    )
    assert not {k for k in _keys(body) if "password" in k or "encrypted" in k or "token" in k}
    assert not _keys(body) & {"account_number", "provider_recipient_reference", "raw_metadata"}

    other = _create_user(pg_session_factory, email="export-other@example.test")
    other_headers = _auth_headers(other, settings.JWT_SECRET)
    # A user id in the query changes nothing: the export always belongs to the token's owner.
    theirs = client.get(URL, params={"user_id": str(user.id)}, headers=other_headers).json()
    assert theirs["profile"]["id"] == str(other.id)
    assert theirs["accounts"] == theirs["rules"] == theirs["transactions"] == []
    assert theirs["destinations"] == {"wallets": [], "beneficiaries": []}


def test_export_requires_a_verified_user_and_is_rate_limited(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, user, headers, settings = split_api

    assert client.get(URL).status_code == 401
    with pg_session_factory() as session:
        verified_at = session.get(User, user.id).email_verified_at
        session.get(User, user.id).email_verified_at = None
        session.commit()
    unverified = client.get(URL, headers=headers)
    assert unverified.status_code == 403
    assert unverified.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"
    with pg_session_factory() as session:
        session.get(User, user.id).email_verified_at = verified_at
        session.commit()

    client.app.state.rate_limiter.reset()
    for _ in range(settings.RATE_LIMIT_EXPORT_MAX):
        assert client.get(URL, headers=headers).status_code == 200
    limited = client.get(URL, headers=headers)
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) >= 1
    with pg_session_factory() as session:
        exports = session.scalars(
            select(AuditLog.id).where(AuditLog.action == "user.data_exported")
        ).all()
        assert len(exports) == settings.RATE_LIMIT_EXPORT_MAX
