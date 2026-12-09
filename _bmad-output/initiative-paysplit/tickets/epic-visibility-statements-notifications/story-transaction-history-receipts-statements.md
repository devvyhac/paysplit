---
type: story
title: "Transaction history, details, receipts and statements"
status: review
epic: E05
prd: [FR-22, FR-23]
---

# Transaction history, details, receipts and statements

## Scope

A read model over authoritative records (no new tables). Transaction types:

| Type | Source record |
|---|---|
| `salary_received` | `salary_payments` with status `credited` |
| `wallet_allocation` | `split_execution_items` to a wallet |
| `beneficiary_transfer` | `split_execution_items` to a beneficiary, status from `beneficiary_transfers` |
| `wallet_to_salary` | `wallet_salary_requests` |

Skipped rules move no money and are not transactions (see split history). Ids look like `<kind>-<uuid>`.

Endpoints (all verified-email bearer auth):

- `GET /api/v1/transactions?type&status&wallet_id&beneficiary_id&from&to&q&limit&offset`: newest first. `type` and `status` repeat for multiple values. `q` searches reference, current destination name and type.
- `GET /api/v1/transactions/{id}`: detail with source, destination, rule and execution link, provider reference, `fees_kobo`, `failure_reason`, `status_note`, and masked beneficiary account.
- `GET /api/v1/transactions/{id}/receipt`: PDF, successful transactions only.
- `GET /api/v1/transactions/statement?from&to&format=csv|pdf`: totals count successful transactions only and are listed with `pending_kobo` separately. A statement covers up to 366 days and 10,000 rows.

## Decisions and known gaps

- `processing` and `pending` show a `status_note` saying the payment is not failed (PRD: uncertain is not failed).
- `fees_kobo` is always 0. No fee schedule is approved and no `transfer_fee` ledger postings are created. Revisit when fees ship.
- Receipts and statements are text PDFs from a small in-repo writer, with no new dependency. Branding and layout are minimal.
- Refunds appear as a `reversed` beneficiary transfer; no separate refund row exists.
- CSV cells starting with `=`, `+`, `-` or `@` are prefixed with `'` to block formula injection.
- Duplicate provider events cannot duplicate rows, because rows derive from unique-keyed records.

## Verification

Unit tests for the PDF writer, CSV hardening and totals. Integration test `tests/integration/test_transactions.py` covers listing, filters, search, detail, receipt, CSV and PDF statements, cross-user 404 and unauthenticated 401, against PostgreSQL.

## Frontend handoff

- **Screens:** Transactions list, transaction detail drawer, receipt download, and statement download (CSV or PDF) with a date-range picker. Not wired in `frontend/`; create the follow-up frontend story and link it here.
- **Contract:** 401 unauthenticated, 403 unverified email, 404 `TRANSACTION_NOT_FOUND` for an unknown or foreign id, 409 `RECEIPT_NOT_AVAILABLE` when status is not `success`, 400 `INVALID_DATE_RANGE` or `STATEMENT_PERIOD_TOO_LARGE`. Amounts are integer kobo. Statuses: `pending`, `processing`, `success`, `failed`, `reversed`. Render `status_note` for pending and processing rows, and never as a failure. Downloads return `Content-Disposition: attachment`, so fetch with the bearer token and save the blob.
- **Browser-to-API acceptance check:** after a salary pay-in and Run Now, open Transactions. The list must show the salary row and each allocation, matching `GET /splits/{id}`. Open one row for its detail, download its receipt, and download a statement for today. Statement totals must equal the sum of the listed successful rows.
- **Also unblocks:** the dashboard recent-activity feed (FR-21).
