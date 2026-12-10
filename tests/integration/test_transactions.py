"""Real PostgreSQL coverage for transaction history, receipts and statements (FR-22, FR-23)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from tests.integration.test_salary_collection import _auth_headers, _create_user
from tests.integration.test_split_execution import _prepare, split_api  # noqa: F401

from paysplit.modules.salary.models import SalaryPayment
from paysplit.modules.splits.models import SplitExecutionItem

BASE = "/api/v1/transactions"


def _run_split(client, headers, payment_id, key="tx-run"):
    run = client.post(
        "/api/v1/splits/run-now",
        headers={**headers, "Idempotency-Key": key},
        json={"salary_payment_id": str(payment_id), "confirm": True},
    )
    assert run.status_code == 200, run.text


def test_history_filters_detail_receipt_and_statement(split_api, pg_session_factory):  # noqa: F811
    client, _user, headers, settings = split_api
    wallet_id, payment_id = _prepare(split_api, pg_session_factory, "tx-history-payment")
    _run_split(client, headers, payment_id)

    listing = client.get(BASE, headers=headers)
    assert listing.status_code == 200, listing.text
    body = listing.json()
    assert body["total"] == 2
    assert {i["type"] for i in body["items"]} == {"salary_received", "wallet_allocation"}
    by_type = {i["type"]: i for i in body["items"]}
    assert by_type["salary_received"]["amount_kobo"] == 100_000
    assert by_type["wallet_allocation"]["amount_kobo"] == 25_000
    assert by_type["wallet_allocation"]["destination"] == "Emergency"
    assert by_type["wallet_allocation"]["category"] == "emergency"
    assert by_type["salary_received"]["category"] is None
    renamed = client.patch(
        f"/api/v1/wallets/{wallet_id}", headers=headers, json={"category": "travel"}
    )
    assert renamed.status_code == 200, renamed.text
    kept = client.get(BASE, headers=headers, params={"wallet_id": wallet_id}).json()["items"]
    assert [i["category"] for i in kept] == ["emergency"]
    assert all(i["status"] == "success" and i["receipt_available"] for i in body["items"])

    only_alloc = client.get(BASE, headers=headers, params={"type": "wallet_allocation"})
    assert only_alloc.json()["total"] == 1
    assert client.get(BASE, headers=headers, params={"wallet_id": wallet_id}).json()["total"] == 1
    assert client.get(BASE, headers=headers, params={"status": "failed"}).json()["total"] == 0
    assert client.get(BASE, headers=headers, params={"q": "Emergency"}).json()["total"] == 1
    assert (
        client.get(BASE, headers=headers, params={"q": "tx-history-payment"}).json()["total"] == 1
    )
    assert client.get(BASE, headers=headers, params={"q": "%"}).json()["total"] == 0
    tomorrow = (datetime.now(UTC) + timedelta(days=1)).date().isoformat()
    assert client.get(BASE, headers=headers, params={"from": tomorrow}).json()["total"] == 0
    bad = client.get(BASE, headers=headers, params={"from": tomorrow, "to": "2020-01-01"})
    assert bad.status_code == 400

    alloc = by_type["wallet_allocation"]
    detail = client.get(f"{BASE}/{alloc['id']}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["rule"]["name"] == "Emergency allocation"
    assert detail.json()["execution_id"] is not None

    receipt = client.get(f"{BASE}/{alloc['id']}/receipt", headers=headers)
    assert receipt.status_code == 200
    assert receipt.headers["content-type"] == "application/pdf"
    assert receipt.content.startswith(b"%PDF")

    today = datetime.now(UTC).date().isoformat()
    params = {"from": today, "to": tomorrow}
    csv_resp = client.get(f"{BASE}/statement", headers=headers, params=params)
    assert csv_resp.status_code == 200, csv_resp.text
    assert "text/csv" in csv_resp.headers["content-type"]
    assert "tx-history-payment" in csv_resp.text
    assert "# total_salary_received_kobo,100000" in csv_resp.text
    assert "# total_wallet_allocations_kobo,25000" in csv_resp.text
    pdf_resp = client.get(f"{BASE}/statement", headers=headers, params={**params, "format": "pdf"})
    assert pdf_resp.content.startswith(b"%PDF")
    too_long = client.get(
        f"{BASE}/statement", headers=headers, params={"from": "2020-01-01", "to": today}
    )
    assert too_long.status_code == 400

    other = _create_user(pg_session_factory, email="tx-other@example.test")
    other_headers = _auth_headers(other, settings.JWT_SECRET)
    assert client.get(BASE, headers=other_headers).json()["total"] == 0
    assert client.get(f"{BASE}/{alloc['id']}", headers=other_headers).status_code == 404
    assert client.get(f"{BASE}/{alloc['id']}/receipt", headers=other_headers).status_code == 404
    assert client.get(f"{BASE}/not-an-id", headers=headers).status_code == 404
    assert client.get(BASE).status_code == 401


def test_category_of_records_made_before_it_was_stored(split_api, pg_session_factory):  # noqa: F811
    client, _user, headers, _settings = split_api
    wallet_id, payment_id = _prepare(split_api, pg_session_factory, "tx-old-category")
    _run_split(client, headers, payment_id, key="tx-old-category-run")
    with pg_session_factory() as session:
        item = session.scalar(select(SplitExecutionItem))
        item.destination_snapshot = {
            k: v for k, v in item.destination_snapshot.items() if k != "category"
        }
        session.commit()
    rows = client.get(BASE, headers=headers, params={"wallet_id": wallet_id}).json()["items"]
    assert [i["category"] for i in rows] == ["emergency"]


def test_statement_balances_carry_over_and_add_up(split_api, pg_session_factory):  # noqa: F811
    client, _user, headers, _settings = split_api
    _wallet_id, payment_id = _prepare(split_api, pg_session_factory, "tx-balances")
    _run_split(client, headers, payment_id, key="tx-balances-run")
    today = datetime.now(UTC).date()
    # Paid last week but posted today: the statement counts it in the period it lists it under.
    with pg_session_factory() as session:
        session.get(SalaryPayment, payment_id).paid_at = datetime.now(UTC) - timedelta(days=7)
        session.commit()

    def balances(first: date, last: date) -> dict[str, int]:
        response = client.get(
            f"{BASE}/statement",
            headers=headers,
            params={"from": first.isoformat(), "to": last.isoformat()},
        )
        assert response.status_code == 200, response.text
        figures = {
            key.removeprefix("# "): int(value)
            for key, _, value in (line.partition(",") for line in response.text.splitlines())
            if key.startswith("# ") and "_balance" in key or key.startswith("# salary_account_")
        }
        assert figures["closing_salary_balance_kobo"] == (
            figures["opening_salary_balance_kobo"]
            + figures["salary_account_credits_kobo"]
            - figures["salary_account_debits_kobo"]
        )
        return figures

    before = balances(today - timedelta(days=30), today - timedelta(days=8))
    assert set(before.values()) == {0}
    paid = balances(today - timedelta(days=7), today - timedelta(days=1))
    assert paid["opening_salary_balance_kobo"] == 0
    assert paid["salary_account_credits_kobo"] == 100_000
    assert paid["closing_salary_balance_kobo"] == 100_000
    split = balances(today, today)
    assert split["opening_salary_balance_kobo"] == paid["closing_salary_balance_kobo"]
    assert split["salary_account_debits_kobo"] == 25_000
    assert split["closing_salary_balance_kobo"] == 75_000
    assert split["opening_wallet_balance_kobo"] == 0
    assert split["closing_wallet_balance_kobo"] == 25_000
    current = client.get("/api/v1/salary-account/balance", headers=headers).json()
    assert current["balance_kobo"] == split["closing_salary_balance_kobo"]
