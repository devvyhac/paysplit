---
id: 2
type: story
title: "Flutterwave virtual collection account, pay-in webhook & sandbox simulation"
parent: epic-salary-collection-ledger
covers:
  - E02-REQ-05
  - E02-REQ-06
  - E02-REQ-07
  - E02-REQ-08
okrs:
  - OKR-1
  - OKR-2
  - OKR-3
  - OKR-4
invariants:
  - INV-1
  - INV-5
  - INV-13
context:
  - _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md
  - docs/PaySplit Backend Master Build Specification for AI Agents.md
after: [1, '1.2']
refined: true
hitl: true
risk: high
---

# Flutterwave virtual collection account, pay-in webhook & sandbox simulation

## Description

A KYC-approved customer provisions a dedicated Flutterwave **Salary Collection Account**, and signed pay-in webhooks (or `simulate_pay_in()`) credit the `salary` ledger once per `provider_reference` and enqueue a split job. A person configures Flutterwave test-mode credentials in `.env`.

## Requirements

- **E02-REQ-05 (OKR-3) — Provision collection account:** WHEN a KYC-approved user calls `POST /salary-account`, `collection_accounts` shall provision a Flutterwave virtual account linked to a `salary` ledger account.
- **E02-REQ-05 — Idempotent provisioning:** WHEN a user with an existing collection account calls `POST /salary-account`, `collection_accounts` shall return the existing account without creating duplicates.
- **E02-REQ-05 — Unverified provisioning gate:** IF an unverified user calls `POST /salary-account`, THEN `assert_can_disburse` shall reject the request with `403`.
- **E02-REQ-05 — Fetch collection account:** WHEN an authenticated user calls `GET /salary-account`, `collection_accounts` shall return the user's virtual account details with provisioning status.
- **E02-REQ-05 — Provider failure handling:** IF Flutterwave virtual account provisioning fails, THEN `collection_accounts` shall expose `pending` or `failed` status with a retryable next step.
- **E02-REQ-06 (OKR-4) — Webhook authentication and transaction verification:** IF `POST /webhooks/payments` receives a missing or invalid Flutterwave `verif-hash`, THEN `webhooks` shall reject the request with `401`. Verify confirmed transfers with Flutterwave before crediting the ledger.
- **E02-REQ-06 (OKR-2) — Webhook event deduplication:** WHEN `POST /webhooks/payments` receives a duplicate `provider_events` key, `webhooks` shall return `200` without mutating balances.
- **E02-REQ-07 — Confirmed pay-in recording:** WHEN a confirmed pay-in webhook matches a collection account, `salary` shall record one `salary_payments` row per `provider_reference`.
- **E02-REQ-07 — Pay-in ledger credit:** WHEN `salary` records a confirmed pay-in, `ledger` shall credit the user's `salary` account in integer kobo within the same transaction.
- **E02-REQ-07 — Split job enqueue:** WHEN a confirmed pay-in credits a KYC-approved user with active rules, `salary` shall enqueue one `split` job in `jobs`.
- **E02-REQ-07 — Unmatched account flagging:** IF a confirmed pay-in references an unknown collection account number, THEN `salary` shall flag the event for reconciliation.
- **E02-REQ-08 (OKR-3) — Sandbox pay-in simulation:** WHEN `PaymentProvider.simulate_pay_in()` runs in test mode, `salary` shall deliver a signed pay-in event through `POST /webhooks/payments`.
- **E02-REQ-08 (OKR-1, OKR-2) — Concurrent webhook replay:** WHEN five concurrent signed pay-in webhooks hit PostgreSQL, `pytest` shall assert zero duplicate credits or `jobs` rows.

## Invariants & Boundaries

- Binding invariants: `INV-1` (Integer money in kobo), `INV-5` (Idempotent money events), `INV-13` (Real sandbox integrations behind ports; pure core)
- Must not change: Pure `core/` package must remain free of FastAPI, SQLAlchemy, Pydantic, or Flutterwave SDK imports (`AD-1`); services must never hold open DB transactions during Flutterwave HTTP calls (`AD-2`).

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| E02-REQ-05 | `POST /salary-account` for KYC-approved user (called twice) vs unverified user | First `201`/`200` provisions Flutterwave DVA + `salary` ledger account; second returns same account; unverified gets `403` | Integration test |
| E02-REQ-05 | `GET /salary-account` for user with provisioned or pending account | `200` with masked/display account details and status | Integration test |
| E02-REQ-06 | `POST /webhooks/payments` with invalid HMAC vs valid duplicate event | `401` on bad signature; `200` no-op on duplicate `provider_events` key | Integration test |
| E02-REQ-07 | Confirmed pay-in webhook for known vs unknown account | Known: 1 `salary_payments` row, +A kobo ledger credit, 1 `jobs` row; unknown: flagged for reconciliation | Integration test |
| E02-REQ-08 | `simulate_pay_in()` and 5x concurrent signed webhooks against PostgreSQL | 1 `salary_payments` row, 1 ledger credit, 1 `jobs` row, 0 cache drift | Concurrency test |

Verify: Provision a virtual collection account idempotently, fire 5 concurrent signed pay-in webhooks (or `simulate_pay_in()`) against real PostgreSQL, and assert 1 `salary_payments` row, 1 ledger credit, and 1 enqueued `split` job.

## References

- parent — _bmad-output/initiative-paysplit/tickets/epic-salary-collection-ledger/epic-salary-collection-ledger.md, section Requirements
- architecture — _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md, section Invariants and decisions (AD-1, AD-2, AD-3, AD-4, AD-6)
- spec — docs/PaySplit Backend Master Build Specification for AI Agents.md, section 8.5 (Salary pay-in pipeline) and section 10 (E5. Salary account and pay-in)

## Notes

- HITL: A person must configure Flutterwave test-mode credentials (`FLUTTERWAVE_SECRET_KEY`, `FLUTTERWAVE_WEBHOOK_SECRET`) in `.env` before live Flutterwave sandbox verification.
- High-risk check: Beyond functional tests, CI must run 5x concurrent signed pay-in webhooks against real PostgreSQL and verify `verify_account()` reports zero cache drift (`OKR-1`, `OKR-2`).
- Decision: Flutterwave v3 is the active provider. In a local sandbox the simulator delivers a synthetic Flutterwave event through `POST /webhooks/payments`. Provider-originated transfers require transaction verification.

## Frontend handoff

Salary Account Setup sends an authenticated POST to `/api/v1/salary-account` for a user with verified email and approved KYC. The setup action discloses that Flutterwave receives the verified BVN or NIN and contact details. The API returns 201 on first setup, 200 for a repeat, 409 while pending, and 502 for a provider rejection. Authenticated GET returns the current state and bank details.

Use Chromium with disposable local PostgreSQL and a Flutterwave v3 merchant test key to confirm setup and reload show the same active account. Confirm a repeat POST returns the original account and triggers no provider call. The real Flutterwave Test Mode provisioning check passed on 2026-12-09 with a fresh sandbox identity. Pay-in webhook delivery was outside that browser check. See [frontend Story 3](../../../../epic-frontend-backend-integration/tickets/story-connect-salary-account.md#flutterwave-sandbox-verification).
