"""Real PostgreSQL coverage for transaction history, receipts and statements (FR-22, FR-23)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tests.integration.test_salary_collection import _auth_headers, _create_user
from tests.integration.test_split_execution import _prepare, split_api  # noqa: F401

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
