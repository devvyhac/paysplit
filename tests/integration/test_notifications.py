"""In-app notifications: one per money event, no PII, owner-only list and mark-as-read."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from tests.integration.test_mock_transfers import _run_with_beneficiary
from tests.integration.test_money_event_emails import _Outbox, _replay, _transfers, _work
from tests.integration.test_salary_collection import _auth_headers, _create_user
from tests.integration.test_split_execution import split_api  # noqa: F401

from paysplit.adapters.payment.simulator import SimulatedPaymentAdapter
from paysplit.modules.notifications.models import Notification

URL = "/api/v1/notifications"


def _types(session_factory) -> list[str]:
    with session_factory() as session:
        return sorted(session.scalars(select(Notification.type)))


def test_one_notification_per_event_including_replay(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, _user, headers, _settings = split_api
    execution_id = _run_with_beneficiary(split_api, pg_session_factory, "notify")
    first = _transfers(pg_session_factory)[0]
    provider = SimulatedPaymentAdapter({first.reference: "failed"})
    outbox = _Outbox()
    assert _types(pg_session_factory) == ["salary_received"]

    _work(pg_session_factory, outbox, provider)
    failed = _transfers(pg_session_factory)[0]
    _replay(pg_session_factory, failed, "failed", "n-fail")
    _replay(pg_session_factory, failed, "failed", "n-fail")
    assert _types(pg_session_factory) == ["payout_failed", "salary_received"]

    retried = client.post(f"/api/v1/splits/{execution_id}/retry-failed", headers=headers)
    assert retried.status_code == 200, retried.text
    _work(pg_session_factory, outbox, provider)
    second = _transfers(pg_session_factory)[1]
    for key in ("n-ok", "n-ok"):
        _replay(pg_session_factory, second, "success", key)
    for key in ("n-rev", "n-rev", "n-rev-2"):
        _replay(pg_session_factory, second, "reversed", key)

    assert _types(pg_session_factory) == [
        "payout_failed",
        "payout_reversed",
        "payout_succeeded",
        "salary_received",
        "split_completed",
    ]
    body = client.get(URL, headers=headers).json()
    assert body["total"] == body["unread_count"] == 5
    assert set(body["items"][0]) == {
        "id",
        "type",
        "amount_kobo",
        "currency",
        "transaction_id",
        "read_at",
        "created_at",
    }
    # Every notification links to a transaction its owner can open.
    for item in body["items"]:
        detail = client.get(f"/api/v1/transactions/{item['transaction_id']}", headers=headers)
        assert detail.status_code == 200, detail.text
        # A split notification links to its salary but reports what the rules paid.
        if item["type"] != "split_completed":
            assert detail.json()["amount_kobo"] == item["amount_kobo"]


def test_list_and_mark_read_are_owner_only(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, _user, headers, settings = split_api
    _run_with_beneficiary(split_api, pg_session_factory, "notify-owner")
    _work(pg_session_factory, _Outbox(), SimulatedPaymentAdapter())
    items = client.get(URL, headers=headers).json()["items"]
    assert len(items) == 3
    target = f"{URL}/{items[0]['id']}/read"

    other = _create_user(pg_session_factory, email="other@example.test")
    other_headers = _auth_headers(other, settings.JWT_SECRET)
    assert client.get(URL, headers=other_headers).json()["items"] == []
    for url in (target, f"{URL}/{uuid.uuid4()}/read"):
        response = client.post(url, headers=other_headers)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "NOTIFICATION_NOT_FOUND"
    assert client.get(URL, headers=headers).json()["unread_count"] == 3
    assert client.get(URL).status_code == 401
    assert client.post(target).status_code == 401

    first = client.post(target, headers=headers)
    assert first.status_code == 200, first.text
    assert first.json()["read_at"] is not None
    assert client.post(target, headers=headers).json()["read_at"] == first.json()["read_at"]

    unread = client.get(URL, params={"unread": True}, headers=headers).json()
    assert (unread["total"], unread["unread_count"]) == (2, 2)
    assert unread["items"][0]["id"] == items[1]["id"]
    page = client.get(URL, params={"limit": 1, "offset": 1}, headers=headers).json()
    assert page["total"] == 3
    assert [i["id"] for i in page["items"]] == [items[1]["id"]]
    assert client.get(URL, params={"limit": 101}, headers=headers).status_code == 422
