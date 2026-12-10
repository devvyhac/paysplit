"""One split rule's execution history (FR-17)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from tests.integration.test_salary_collection import _auth_headers, _create_user
from tests.integration.test_split_execution import _prepare, split_api  # noqa: F401
from tests.integration.test_transfer_lifecycle import _run_payout

from paysplit.adapters.payment.port import PayInWebhookEvent
from paysplit.modules.salary.models import SalaryPayment
from paysplit.modules.webhooks.service import ingest_payment_event


def _run(client, headers, payment_id, key: str) -> str:
    response = client.post(
        "/api/v1/splits/run-now",
        headers=headers | {"Idempotency-Key": key},
        json={"salary_payment_id": str(payment_id), "confirm": True},
    )
    assert response.status_code == 200, response.text
    return response.json()["execution"]["id"]


def test_history_survives_rule_edits_and_deletion(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, _user, headers, _settings = split_api
    wallet_id, payment_id = _prepare(split_api, pg_session_factory, "rule-history-1")
    (rule,) = client.get("/api/v1/rules", headers=headers).json()
    url = f"/api/v1/rules/{rule['id']}/executions"
    assert client.get(url, headers=headers).json() == {
        "total": 0,
        "limit": 20,
        "offset": 0,
        "items": [],
    }
    first_run = _run(client, headers, payment_id, "rule-history-1")

    edited = client.patch(
        f"/api/v1/rules/{rule['id']}",
        headers=headers,
        json={"name": "Rainy day", "value": 30_000},
    )
    assert edited.status_code == 200, edited.text
    second_payment = _second_payment(split_api, pg_session_factory, "rule-history-2")
    second_run = _run(client, headers, second_payment, "rule-history-2")
    assert client.delete(f"/api/v1/rules/{rule['id']}", headers=headers).status_code == 200
    assert client.get(f"/api/v1/rules/{rule['id']}", headers=headers).status_code == 404

    history = client.get(url, headers=headers)
    assert history.status_code == 200, history.text
    assert history.json()["total"] == 2
    newest, oldest = history.json()["items"]
    assert [newest["execution_id"], oldest["execution_id"]] == [second_run, first_run]
    assert [newest["rule_name"], oldest["rule_name"]] == ["Rainy day", "Emergency allocation"]
    assert [newest["rule_value"], oldest["rule_value"]] == [30_000, 25_000]
    assert [newest["allocated_kobo"], oldest["allocated_kobo"]] == [30_000, 25_000]
    assert oldest["destination_id"] == wallet_id
    assert oldest["destination_name"] == "Emergency"
    assert oldest["status"] == "success" and oldest["receipt_available"]
    transaction = client.get(f"/api/v1/transactions/{oldest['transaction_id']}", headers=headers)
    assert transaction.status_code == 200, transaction.text

    page = client.get(url, headers=headers, params={"limit": 1, "offset": 1}).json()
    assert page["total"] == 2 and page["limit"] == 1 and page["offset"] == 1
    assert [item["execution_id"] for item in page["items"]] == [first_run]
    assert client.get(url, headers=headers, params={"limit": 101}).status_code == 422


def _second_payment(split_api, pg_session_factory, reference: str):  # noqa: F811
    """Another confirmed pay-in into the account _prepare opened."""
    client, _user, headers, _settings = split_api
    account = client.get("/api/v1/salary-account", headers=headers).json()
    with pg_session_factory() as session:
        outcome = ingest_payment_event(
            session,
            event=PayInWebhookEvent(
                provider="simulator",
                event_key=reference,
                event_type="salary.pay_in",
                provider_reference=reference,
                account_number=account["account_number"],
                amount_kobo=100_000,
                currency="NGN",
                paid_at=datetime.now(UTC),
                is_confirmed_pay_in=True,
                raw_metadata={"simulated": True},
            ),
        )
        assert outcome == "credited"
        payment_id = session.scalar(
            select(SalaryPayment.id).where(SalaryPayment.provider_reference == reference)
        )
        session.commit()
    return payment_id


def test_history_is_owner_only(split_api, pg_session_factory):  # noqa: F811
    client, _user, headers, settings = split_api
    run_id = _run_payout(split_api, pg_session_factory, "rule-history-owner")
    rules = client.get("/api/v1/rules", headers=headers).json()
    bank_rule = next(r for r in rules if r["destination_type"] == "beneficiary")
    url = f"/api/v1/rules/{bank_rule['id']}/executions"

    (item,) = client.get(url, headers=headers).json()["items"]
    assert item["execution_id"] == run_id and item["destination_type"] == "beneficiary"
    detail = client.get(f"/api/v1/splits/{run_id}", headers=headers).json()
    assert item["transaction_id"] == detail["items"][1]["transaction_id"]

    other = _create_user(pg_session_factory, email="rule-history-other@example.test")
    other_headers = _auth_headers(other, settings.JWT_SECRET)
    for path in (url, f"/api/v1/rules/{uuid.uuid4()}/executions"):
        response = client.get(path, headers=other_headers)
        assert response.status_code == 404, response.text
        assert response.json()["error"]["code"] == "SPLIT_RULE_NOT_FOUND"
    assert client.get(url).status_code == 401
