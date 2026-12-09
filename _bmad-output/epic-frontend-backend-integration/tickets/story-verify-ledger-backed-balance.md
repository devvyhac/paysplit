---
id: 4
type: story
title: "Verify ledger-backed salary balance in the frontend"
parent: epic-frontend-backend-integration
covers: [REQ-04]
context: [frontend/src/pages/DashboardPage.tsx]
after: [3]
refined: false
hitl: false
risk: high
---

# Verify ledger-backed salary balance in the frontend

## Description

Users can see a salary balance backed by the ledger after a confirmed pay-in. The backend ledger remains the source of truth.

## Requirements

- **REQ-04** WHEN the dashboard displays a live salary balance, the frontend shall use the authenticated ledger-backed read response.
- **REQ-04** WHEN the balance response contains integer kobo, the frontend shall format the amount as NGN.
- **REQ-04** IF the balance API is unavailable, THEN the frontend shall show that live balance is unavailable.

## Verification

Verify: Using backend sandbox tooling, post a confirmed pay-in and compare the dashboard balance to the ledger-backed API. Refresh, replay the same provider event, and confirm the displayed balance increments once. Check an API failure and verify that fixture totals never appear as live balances.

## References

- Backend story 2.1 — _bmad-output/initiative-paysplit/tickets/epic-salary-collection-ledger/tickets/story-pure-money-ledger-rules-immutable-postgresql-ledger-row-lock-plan.md
- Existing frontend — frontend/src/pages/DashboardPage.tsx

## Notes

- Risk: An incorrect displayed balance can cause a user to make financial decisions on the wrong amount.
- Compare the displayed amount to the exact kobo delta after the duplicate event. Dependency: backend story 5.1 (balances and dashboard) supplies the planned read API. The salary-account response contains account details, with no balance field.

### Blocked by backend story 5.1

Backend story 5.1, **Balances, dashboard, filtered transaction history, JSON receipts, CSV & export**, is still planned. The current FastAPI router has no authenticated salary ledger balance read. The [backend ticket entry](../../initiative-paysplit/tickets/epic-visibility-statements-notifications/tickets/tickets.toml) tracks this dependency.

When the route ships, sign in as a user with a provisioned salary account and capture the starting balance from the authenticated read. Use backend sandbox tooling to confirm a pay-in for a known integer kobo amount. Reload the dashboard and compare the displayed NGN amount with the API balance and exact ledger delta. Replay the same provider event, reload again, and confirm no additional credit in the ledger, API or UI. Fail the balance read and verify the unavailable state.

### Interim balance read (2026-12-09)

`GET /api/v1/salary-account/balance` (bearer auth) returns `{ledger_account_id, currency, balance_kobo}` from the salary ledger account. It returns 404 `COLLECTION_ACCOUNT_NOT_FOUND` before provisioning and 401 without a token. `AppStateContext` loads it for real (non-demo) sessions on sign-in, every 15 seconds and on window focus. The dashboard Salary Account Balance card shows the amount, `₦0` when no account exists, and "Balance unavailable" when the read fails. Backend story 5.1 may replace this route with the full dashboard read.

Checked against real Paystack test-mode transfers into Neon (`verified_funds`): four credited pay-ins totalling 71,000,000 kobo matched the API for that user, and a second user returned 0. Remaining: a Chromium check of the dashboard card, a replayed provider event, and a forced API failure.
