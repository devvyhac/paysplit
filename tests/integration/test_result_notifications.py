"""Verification results and completed splits are reported to their owner, once."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from tests.conftest import make_test_settings
from tests.integration.test_balance_split import _rule
from tests.integration.test_mock_transfers import _run_with_beneficiary
from tests.integration.test_money_event_emails import _Outbox, _replay, _transfers, _work
from tests.integration.test_profile_kyc_flows import _auth_headers, _create_user
from tests.integration.test_split_execution import _prepare, split_api  # noqa: F401

from paysplit.adapters.payment.simulator import SimulatedPaymentAdapter
from paysplit.adapters.verification.didit import DiditVerificationAdapter
from paysplit.adapters.verification.router import VerificationRouter
from paysplit.common.errors import ForbiddenError
from paysplit.main import create_app
from paysplit.modules.auth.models import User
from paysplit.modules.kyc.models import KycVerification
from paysplit.modules.kyc.service import assert_kyc_approved
from paysplit.modules.notifications.models import Notification
from paysplit.worker import run_once

SELFIE = "data:image/jpeg;base64,AAAAAAAAAAAA"


def _notifications(factory, prefix: str) -> list[Notification]:
    with factory() as session:
        query = select(Notification).where(Notification.type.like(f"{prefix}%"))
        return list(session.scalars(query.order_by(Notification.created_at)))


def _didit(settings, *, match: str = "full_match", liveness: str | int = "Approved"):
    """The real adapter over a stubbed transport: no request leaves the process."""

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v3/passive-liveness/":
            if isinstance(liveness, int):
                return httpx.Response(liveness)
            return httpx.Response(200, json={"liveness": {"status": liveness}})
        validation = {
            "status": {"full_match": "Approved", "no_match": "Declined"}.get(match, "In Review"),
            "match_type": match,
            "validations": {"identification_number": "full_match", "full_name": match},
        }
        return httpx.Response(200, json={"database_validation": validation})

    return DiditVerificationAdapter(
        api_key="test-key",
        webhook_secret=settings.DIDIT_WEBHOOK_SECRET,
        base_url="http://didit.invalid",
        client=httpx.Client(transport=httpx.MockTransport(handle)),
    )


@pytest.fixture
def kyc_api(pg_session_factory):
    settings = make_test_settings()
    app = create_app(settings)
    app.state.session_factory = pg_session_factory
    try:
        with TestClient(app) as client:
            yield client, app, settings
    finally:
        app.state.engine.dispose()


def _onboard(kyc_api, factory, email: str, **didit):
    client, app, settings = kyc_api
    app.state.verification_router = VerificationRouter({"NG": _didit(settings, **didit)})
    user = _create_user(factory, email=email)
    headers = _auth_headers(user, settings.JWT_SECRET)
    profile = client.put(
        "/api/v1/me/profile",
        headers=headers,
        json={"country": "NG", "phone": "+2348031234567"},
    )
    assert profile.status_code == 200, profile.text
    return user, headers


def _start(client, headers, **body):
    response = client.post(
        "/api/v1/kyc/start", headers=headers, json={"identifier": "22233344455"} | body
    )
    assert response.status_code == 200, response.text
    return response.json()


def _webhook(client, settings, payload: dict) -> dict:
    raw = json.dumps(payload).encode()
    signature = hmac.new(settings.DIDIT_WEBHOOK_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    response = client.post(
        "/api/v1/webhooks/kyc",
        content=raw,
        headers={"Content-Type": "application/json", "X-Signature-V2": signature},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _sent(factory) -> list[str]:
    outbox = _Outbox()
    run_once(factory, outbox)
    return [message.text for message in outbox.sent]


@pytest.mark.parametrize(
    ("didit", "status"),
    [({}, "approved"), ({"match": "no_match"}, "rejected"), ({"liveness": "Declined"}, "rejected")],
)
def test_synchronous_result_is_emailed_and_notified(kyc_api, pg_session_factory, didit, status):
    client, _app, _settings = kyc_api
    _user, headers = _onboard(kyc_api, pg_session_factory, "sync@example.test", **didit)

    assert _start(client, headers, id_type="bvn", selfie_image=SELFIE)["overall_status"] == status

    [email] = _sent(pg_session_factory)
    assert f"status is now {status}." in email
    feed = client.get("/api/v1/notifications", headers=headers).json()
    [item] = feed["items"]
    assert item["type"] == f"kyc_{status}"
    assert (item["amount_kobo"], item["currency"], item["transaction_id"]) == (None, None, None)


def test_a_failed_liveness_call_leaves_nothing_to_finish_with_another_selfie(
    kyc_api, pg_session_factory
):
    client, _app, _settings = kyc_api
    _user, headers = _onboard(kyc_api, pg_session_factory, "down@example.test", liveness=503)

    body = {"identifier": "22233344455", "id_type": "nin", "selfie_image": SELFIE}
    response = client.post("/api/v1/kyc/start", headers=headers, json=body)

    assert response.status_code == 503, response.text
    assert client.get("/api/v1/kyc/status", headers=headers).json()["next_action"] == "start_kyc"
    assert _notifications(pg_session_factory, "kyc") == []


def test_unfinished_standalone_check_restarts_instead_of_taking_a_new_selfie(
    kyc_api, pg_session_factory
):
    client, _app, _settings = kyc_api
    user, headers = _onboard(kyc_api, pg_session_factory, "legacy@example.test")
    # The state older code left behind: identity passed, no liveness, no session to tie it to.
    with pg_session_factory() as session:
        session.add(
            KycVerification(
                user_id=user.id,
                provider="didit",
                overall_status="in_progress",
                id_type="nin",
                identifier_encrypted="unused",
                identifier_last4="4455",
                identity_status="passed",
                liveness_status="not_started",
            )
        )
        session.commit()

    assert client.get("/api/v1/kyc/status", headers=headers).json()["next_action"] == "restart_kyc"
    live = client.post("/api/v1/kyc/liveness", headers=headers, json={"selfie_image": SELFIE})
    assert (live.status_code, live.json()["error"]["code"]) == (409, "KYC_RESTART_REQUIRED")

    restarted = _start(client, headers, id_type="nin", selfie_image=SELFIE)
    assert restarted["overall_status"] == "approved"
    assert [n.type for n in _notifications(pg_session_factory, "kyc")] == ["kyc_approved"]


def test_kyc_calls_are_limited_per_user_across_the_paid_routes(kyc_api, pg_session_factory):
    client, app, _settings = kyc_api
    app.state.settings = make_test_settings(RATE_LIMIT_KYC_MAX=2)
    _user, headers = _onboard(kyc_api, pg_session_factory, "greedy@example.test", match="no_match")
    _other, other_headers = _onboard(
        kyc_api, pg_session_factory, "patient@example.test", match="no_match"
    )
    body = {"identifier": "22233344455", "id_type": "bvn", "selfie_image": SELFIE}

    # A rejected check can be restarted, but not without end.
    for _ in range(2):
        assert _start(client, headers, **body)["overall_status"] == "rejected"
    for path, payload in (
        ("start", body),
        ("submit-code", {"code": "123456"}),
        ("liveness", {"selfie_image": SELFIE}),
    ):
        blocked = client.post(f"/api/v1/kyc/{path}", headers=headers, json=payload)
        assert blocked.status_code == 429, path
        assert 0 < int(blocked.headers["Retry-After"]) <= 3600

    assert client.get("/api/v1/kyc/status", headers=headers).status_code == 200
    assert _start(client, other_headers, **body)["overall_status"] == "rejected"


def test_callback_without_a_stored_reference_matches_on_vendor_data(kyc_api, pg_session_factory):
    client, _app, settings = kyc_api
    # An unconfirmed identity leaves the check undecided, with no provider reference.
    user, headers = _onboard(kyc_api, pg_session_factory, "hook@example.test", match="partial")
    other, other_headers = _onboard(
        kyc_api, pg_session_factory, "hook-other@example.test", match="partial"
    )
    for who in (headers, other_headers):
        started = _start(client, who, id_type="nin", selfie_image=SELFIE)
        assert started["overall_status"] == "action_required"

    for stranger in ("", "not-a-uuid", str(uuid.uuid4())):
        _webhook(client, settings, {"status": "Approved", "vendor_data": stranger})
    assert _notifications(pg_session_factory, "kyc") == []

    # No event id and no stored reference: each user's callback still counts once.
    for owner in (user, other):
        payload = {"status": "Approved", "vendor_data": str(owner.id)}
        assert _webhook(client, settings, payload) == {"status": "ok", "duplicate": False}
        assert _webhook(client, settings, payload) == {"status": "ok", "duplicate": True}

    assert client.get("/api/v1/kyc/status", headers=headers).json()["overall_status"] == "approved"
    notes = _notifications(pg_session_factory, "kyc")
    assert sorted(n.user_id for n in notes) == sorted([user.id, other.id])
    assert len(_sent(pg_session_factory)) == 2

    # A settled check is not reopened by a callback that only names the user.
    _webhook(client, settings, {"status": "Declined", "vendor_data": str(user.id)})
    with pg_session_factory() as session:
        ver = session.scalar(select(KycVerification).where(KycVerification.user_id == user.id))
        assert ver.overall_status == "approved"
    assert len(_notifications(pg_session_factory, "kyc")) == 2


def test_wallet_split_is_reported_as_completed(split_api, pg_session_factory):  # noqa: F811
    client, _user, headers, _settings = split_api
    _wallet_id, payment_id = _prepare(split_api, pg_session_factory, "completed-wallet")

    _work(pg_session_factory, _Outbox(), SimulatedPaymentAdapter())

    [note] = _notifications(pg_session_factory, "split_")
    assert (note.type, note.amount_kobo) == ("split_completed", 25_000)
    assert note.transaction_id == f"salary-{payment_id}"
    feed = client.get("/api/v1/notifications", headers=headers)
    assert "split_completed" in [item["type"] for item in feed.json()["items"]]


def test_payout_split_completes_only_when_every_payout_succeeds(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, _user, headers, _settings = split_api
    execution_id = _run_with_beneficiary(split_api, pg_session_factory, "completed-payout")
    first = _transfers(pg_session_factory)[0]
    provider = SimulatedPaymentAdapter({first.reference: "failed"})
    assert _notifications(pg_session_factory, "split_") == []

    _work(pg_session_factory, _Outbox(), provider)
    assert _notifications(pg_session_factory, "split_") == []

    retried = client.post(f"/api/v1/splits/{execution_id}/retry-failed", headers=headers)
    assert retried.status_code == 200, retried.text
    _work(pg_session_factory, _Outbox(), provider)
    assert [n.type for n in _notifications(pg_session_factory, "split_")] == ["split_completed"]

    second = _transfers(pg_session_factory)[1]
    _replay(pg_session_factory, second, "success", "completed-again")
    assert len(_notifications(pg_session_factory, "split_")) == 1


def test_split_with_a_skipped_rule_is_not_also_reported_as_completed(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, _user, headers, _settings = split_api
    _prepare(split_api, pg_session_factory, "completed-partial")
    wallet = client.post(
        "/api/v1/wallets", headers=headers, json={"name": "Rent", "category": "rent"}
    )
    wallet_id = wallet.json()["id"]
    _rule(client, headers, priority=2, method="fixed", value=200_000, wallet_id=wallet_id)

    _work(pg_session_factory, _Outbox(), SimulatedPaymentAdapter())

    assert [n.type for n in _notifications(pg_session_factory, "split_")] == ["split_partial"]


def _gate(factory, user) -> dict | None:
    """What the money gate says: None when the owner may transact."""
    with factory() as session:
        try:
            assert_kyc_approved(session, session.get(User, user.id), action="split_execution")
        except ForbiddenError as refused:
            return refused.details
    return None


def _status(client, headers) -> tuple[str, str]:
    body = client.get("/api/v1/kyc/status", headers=headers).json()
    return body["overall_status"], body["next_action"]


def test_unconfirmed_identity_asks_the_user_to_act_and_to_start_again(kyc_api, pg_session_factory):
    client, app, settings = kyc_api
    user, headers = _onboard(kyc_api, pg_session_factory, "act@example.test", match="partial")

    started = _start(client, headers, id_type="nin", selfie_image=SELFIE)

    assert (started["overall_status"], started["next_action"]) == (
        "action_required",
        "restart_kyc",
    )
    assert started["failure_reason"]
    assert _gate(pg_session_factory, user)["next_step"] == "restart_kyc"
    prompts = client.get("/api/v1/dashboard", headers=headers).json()["prompts"]
    assert "needs your attention" in prompts[0]["message"]

    app.state.verification_router = VerificationRouter({"NG": _didit(settings)})
    assert _start(client, headers, id_type="nin", selfie_image=SELFIE)["overall_status"] == (
        "approved"
    )
    assert _gate(pg_session_factory, user) is None


def test_expired_document_withdraws_approval_until_verified_again(kyc_api, pg_session_factory):
    client, _app, settings = kyc_api
    user, headers = _onboard(kyc_api, pg_session_factory, "expiry@example.test")
    _start(client, headers, id_type="bvn", selfie_image=SELFIE)
    assert _gate(pg_session_factory, user) is None

    # A session that only ran out says nothing about an approval already given.
    for status in ("Expired", "Abandoned", "Resubmitted", "Declined"):
        _webhook(client, settings, {"status": status, "vendor_data": str(user.id)})
    assert _status(client, headers) == ("approved", "complete")

    payload = {"status": "Kyc Expired", "session_id": "s-exp", "vendor_data": str(user.id)}
    _webhook(client, settings, payload)

    assert _status(client, headers) == ("reverification_required", "restart_kyc")
    assert _gate(pg_session_factory, user) == {
        "next_step": "restart_kyc",
        "action": "split_execution",
        "overall_status": "reverification_required",
    }
    assert [n.type for n in _notifications(pg_session_factory, "kyc")] == [
        "kyc_approved",
        "kyc_reverification_required",
    ]
    # It can only withdraw: a later approval naming the user alone does not restore it.
    _webhook(client, settings, {"status": "Approved", "vendor_data": str(user.id)})
    assert _status(client, headers)[0] == "reverification_required"

    assert _start(client, headers, id_type="bvn", selfie_image=SELFIE)["overall_status"] == (
        "approved"
    )
    assert _gate(pg_session_factory, user) is None


def test_resubmission_request_reopens_a_session_and_approval_closes_it(kyc_api, pg_session_factory):
    client, _app, settings = kyc_api
    user, headers = _onboard(kyc_api, pg_session_factory, "redo@example.test")
    with pg_session_factory() as session:
        session.add(
            KycVerification(
                user_id=user.id,
                provider="didit",
                provider_reference="s-redo",
                overall_status="rejected",
                id_type="nin",
                identifier_encrypted="unused",
                identifier_last4="4455",
                identity_status="failed",
                liveness_status="passed",
            )
        )
        session.commit()

    def send(status: str) -> None:
        _webhook(client, settings, {"status": status, "session_id": "s-redo"})

    # Running out cannot reopen a rejection.
    send("Abandoned")
    assert _status(client, headers) == ("rejected", "restart_kyc")

    send("Resubmitted")
    assert _status(client, headers) == ("action_required", "restart_kyc")
    assert _gate(pg_session_factory, user)["overall_status"] == "action_required"
    send("In Progress")
    assert _status(client, headers)[0] == "action_required"

    send("Approved")
    assert _status(client, headers) == ("approved", "complete")
    assert _gate(pg_session_factory, user) is None
