"""History keeps every payout attempt and the names and accounts used at the time (FR-20, FR-22)."""

from __future__ import annotations

from sqlalchemy import select
from tests.integration.test_split_execution import _prepare, split_api  # noqa: F401
from tests.integration.test_transfer_lifecycle import _run_payout, _StubEmailProvider

from paysplit.adapters.payment.simulator import SimulatedPaymentAdapter
from paysplit.modules.notifications.models import Notification
from paysplit.modules.splits.models import BeneficiaryTransfer, SplitExecutionItem
from paysplit.worker import run_once

BASE = "/api/v1/transactions"


def _settle(factory, outcome: str) -> None:
    with factory() as session:
        references = session.scalars(
            select(BeneficiaryTransfer.reference).where(BeneficiaryTransfer.status == "pending")
        ).all()
    run_once(
        factory,
        _StubEmailProvider(),
        batch_size=20,
        transfer_provider=SimulatedPaymentAdapter({r: outcome for r in references}),
    )


def _search(client, headers, q: str) -> list[dict]:
    return client.get(BASE, headers=headers, params={"q": q}).json()["items"]


def test_every_attempt_keeps_the_name_and_account_it_used(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, user, headers, _settings = split_api
    run_url = f"/api/v1/splits/{_run_payout(split_api, pg_session_factory, 'history-retry')}"
    _settle(pg_session_factory, "failed")

    (beneficiary,) = client.get("/api/v1/beneficiaries", headers=headers).json()["items"]
    edited = client.patch(
        f"/api/v1/beneficiaries/{beneficiary['id']}",
        headers=headers,
        json={
            "name": "New landlord",
            "bank_code": "044",
            "bank_name": "Access Bank",
            "account_number": "9876543210",
        },
    )
    assert edited.status_code == 200, edited.text
    assert client.post(f"{run_url}/retry-failed", headers=headers).status_code == 200
    _settle(pg_session_factory, "success")

    rows = client.get(BASE, headers=headers, params={"type": "beneficiary_transfer"}).json()
    assert rows["total"] == 2
    newest, first = rows["items"]
    assert [first["status"], newest["status"]] == ["failed", "success"]
    assert first["id"] != newest["id"] and first["reference"] != newest["reference"]
    assert {r["description"] for r in rows["items"]} == {"Transfer to Rent"}
    assert [first["receipt_available"], newest["receipt_available"]] == [False, True]

    old = client.get(f"{BASE}/{first['id']}", headers=headers).json()
    assert old["status"] == "failed" and old["failure_reason"]
    assert old["destination_account"]["bank_name"] == "Guaranty Trust Bank"
    assert old["destination_account"]["account_last4"] == "6789"
    new = client.get(f"{BASE}/{newest['id']}", headers=headers).json()
    assert new["destination_account"]["bank_name"] == "Access Bank"
    assert new["destination_account"]["account_last4"] == "3210"

    # Links made before attempts were listed name the run item: they open the newest attempt.
    with pg_session_factory() as session:
        item_id = session.scalar(
            select(SplitExecutionItem.id).where(
                SplitExecutionItem.destination_type == "beneficiary"
            )
        )
        notified = dict(
            session.execute(
                select(Notification.type, Notification.transaction_id).where(
                    Notification.user_id == user.id, Notification.type.like("payout_%")
                )
            ).all()
        )
    assert client.get(f"{BASE}/transfer-{item_id}", headers=headers).json()["id"] == newest["id"]
    assert notified == {"payout_failed": first["id"], "payout_succeeded": newest["id"]}

    detail = client.get(run_url, headers=headers).json()
    wallet_item, bank_item = detail["items"]
    assert bank_item["destination_name"] == "Rent"
    assert bank_item["destination_detail"] == "Access Bank ••••3210"
    assert bank_item["transaction_id"] == newest["id"] and bank_item["receipt_available"]
    assert client.get(f"{BASE}/{wallet_item['transaction_id']}", headers=headers).status_code == 200

    (run,) = client.get("/api/v1/splits", headers=headers).json()["items"]
    assert run["wallet_allocated_kobo"] == 25_000
    assert run["beneficiary_paid_kobo"] == 20_000
    assert run["beneficiary_pending_kobo"] == 0

    # The failed attempt adds nothing to the money counted as sent.
    sent = client.get(f"/api/v1/beneficiaries/{beneficiary['id']}", headers=headers).json()
    assert sent["total_sent_kobo"] == 20_000
    assert client.get("/api/v1/dashboard", headers=headers).json()["beneficiary_paid_kobo"] == (
        20_000
    )


def test_renaming_a_wallet_leaves_history_and_search_matches_descriptions(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, _user, headers, _settings = split_api
    wallet_id, payment_id = _prepare(split_api, pg_session_factory, "history-wallet")
    run = client.post(
        "/api/v1/splits/run-now",
        headers=headers | {"Idempotency-Key": "history-wallet"},
        json={"salary_payment_id": str(payment_id), "confirm": True},
    )
    assert run.status_code == 200, run.text
    moved = client.post(
        f"/api/v1/wallets/{wallet_id}/move-to-salary",
        headers=headers | {"Idempotency-Key": "history-move"},
        json={"amount_kobo": 5_000},
    )
    assert moved.status_code == 200, moved.text
    renamed = client.patch(
        f"/api/v1/wallets/{wallet_id}", headers=headers, json={"name": "Holiday"}
    )
    assert renamed.status_code == 200, renamed.text

    descriptions = {r["description"] for r in client.get(BASE, headers=headers).json()["items"]}
    assert descriptions == {
        "Salary received",
        "Allocation to Emergency",
        "Moved from Emergency to salary account",
    }
    for q, found in (
        ("salary received", "Salary received"),
        ("Allocation to Emerg", "Allocation to Emergency"),
        ("moved from", "Moved from Emergency to salary account"),
    ):
        assert [r["description"] for r in _search(client, headers, q)] == [found]
    assert _search(client, headers, "Holiday") == []
    (item,) = client.get(f"/api/v1/splits/{run.json()['execution']['id']}", headers=headers).json()[
        "items"
    ]
    assert item["destination_name"] == "Emergency"


def test_a_skipped_payout_has_no_transaction_and_keeps_its_account(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, _user, headers, _settings = split_api
    _wallet_id, payment_id = _prepare(split_api, pg_session_factory, "history-skipped")
    beneficiary = client.post(
        "/api/v1/beneficiaries",
        headers=headers,
        json={
            "name": "School",
            "category": "education",
            "bank_code": "058",
            "bank_name": "Guaranty Trust Bank",
            "account_number": "0123456789",
        },
    ).json()
    rule = client.post(
        "/api/v1/rules",
        headers=headers,
        json={
            "name": "Fees",
            "destination_type": "beneficiary",
            "beneficiary_id": beneficiary["id"],
            "method": "fixed",
            "value": 900_000,
            "priority": 2,
        },
    ).json()
    client.post(f"/api/v1/rules/{rule['id']}/activate", headers=headers)
    run = client.post(
        "/api/v1/splits/run-now",
        headers=headers | {"Idempotency-Key": "history-skipped"},
        json={"salary_payment_id": str(payment_id), "confirm": True},
    )
    assert run.status_code == 200, run.text
    client.patch(
        f"/api/v1/beneficiaries/{beneficiary['id']}",
        headers=headers,
        json={"bank_code": "044", "bank_name": "Access Bank", "account_number": "9876543210"},
    )

    url = f"/api/v1/splits/{run.json()['execution']['id']}"
    skipped = client.get(url, headers=headers).json()["items"][1]
    assert skipped["status"] == "skipped"
    assert skipped["transaction_id"] is None and not skipped["receipt_available"]
    assert skipped["destination_detail"] == "Guaranty Trust Bank ••••6789"
