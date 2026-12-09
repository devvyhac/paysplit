---
type: epic
title: "E02: Salary Collection & Ledger Core"
parent: initiative-paysplit
covers:
  - CAP-2
okrs:
  - OKR-1
  - OKR-2
  - OKR-3
  - OKR-4
invariants:
  - INV-1
  - INV-2
  - INV-3
  - INV-4
  - INV-5
  - INV-13
sources:
  - _bmad-output/initiative-paysplit/initiative-paysplit.md
  - _bmad-output/initiative-paysplit/prd-paysplit/prd-paysplit.md
  - _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md
  - docs/PaySplit Backend Master Build Specification for AI Agents.md
companions:
  - _bmad-output/initiative-paysplit/prd-paysplit/prd-paysplit.md
  - _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md
after:
  - epic-identity-onboarding-kyc
status: done
refined: true
risk: high
---

# E02: Salary Collection & Ledger Core

## Description

Delivers the immutable double-entry ledger core (`Money`, `ledger_rules`, row-locked postings, reversals) and dedicated virtual **Salary Collection Account** provisioning with signed pay-in webhook ingestion and `simulate_pay_in()` (absorbing Master Spec `E3` and `E5`).

## Outcome

Confirmed Flutterwave sandbox pay-ins credit each verified user's salary ledger account once per `provider_reference` with zero-sum immutable entries and exact kobo balances (`OKR-1`, `OKR-2`).

## OKRs

| ID | Measure | Baseline | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-1 | Ledger zero-sum & balance reconciliation accuracy | Greenfield | 100% balanced (`SUM(entries) == 0`), 0 negative balances | 100% balanced + reconciliation detects 0 mismatches | Property-based & concurrent stress tests pass | Real-Postgres `pytest` suite | S1, S2 |
| OKR-2 | Duplicate salary splits or payouts on webhook/retry replay | Greenfield | 0 duplicates on sequential retries | 0 duplicates under concurrent webhook replay | 0 duplicates + `verify_transfer()` recovery | Concurrent webhook replay tests | S2 |
| OKR-3 | P0 + P1 backend capabilities live against real sandboxes | Greenfield | 100% of P0 flows live | 100% of P0 + P1 flows live | P0 + P1 + P2 stretch live | Flutterwave test-mode smoke test | S2 |
| OKR-4 | Backend security & KYC gating enforcement | Greenfield | KYC gates account provisioning | Raw-body webhook sigs + audit logs | `mypy` core clean | Webhook sig & auth tests | S2 |

## Invariants

- **INV-1 — Integer money:** PaySplit shall store and calculate all monetary amounts as integer minor units (`kobo`) with an explicit `currency` (`NGN`), never floating-point numbers.
- **INV-2 — Double-entry balance:** PaySplit shall record every financial movement as a balanced double-entry ledger transaction whose immutable entries sum to `0`.
- **INV-3 — Ledger-derived balances:** PaySplit shall derive every **Salary Collection Account** and **Wallet** balance from ledger entries, updating any cached balance atomically within the same database transaction.
- **INV-4 — Non-negative balances:** IF a debit would reduce a **Salary Collection Account** or **Wallet** balance below `0`, THEN PaySplit shall reject the transaction under row-level locking.
- **INV-5 — Idempotent money events:** PaySplit shall enforce unique idempotency keys on provider events, salary payments, split executions, and external transfers.
- **INV-13 — Real sandbox integrations:** PaySplit shall integrate real provider sandboxes behind vendor-agnostic ports while keeping the core split engine and ledger free of provider SDK imports.

## Requirements

- **E02-REQ-01 — Balanced posting & idempotency:** WHEN a service posts a ledger transaction, `ledger` shall validate zero-sum same-currency entries and return the existing record on duplicate `idempotency_key`.
- **E02-REQ-02 — Ledger immutability:** IF any caller attempts to update or delete `ledger_entries` or `ledger_transactions`, THEN PostgreSQL triggers or privileges shall reject the mutation.
- **E02-REQ-03 — Row locking & overdraft guard:** WHEN debiting a `salary` or `wallet` account under `SELECT ... FOR UPDATE`, `ledger` shall update `cached_balance` atomically and reject negative balances.
- **E02-REQ-04 — Linked reversals:** WHEN a reversal is requested, `ledger` shall post a linked mirror counter-transaction and reject duplicate reversals.
- **E02-REQ-05 (OKR-3) — Virtual collection account provisioning:** WHEN a KYC-approved user calls `POST /salary-account`, `collection_accounts` shall idempotently provision a Flutterwave virtual account and `salary` ledger account.
- **E02-REQ-06 (OKR-4) — Signed pay-in webhook intake:** WHEN `POST /webhooks/payments` receives an event, `webhooks` shall verify the raw-body HMAC signature (`401` on invalid) and deduplicate `provider_events`.
- **E02-REQ-07 — Pay-in confirmation & job dispatch:** WHEN a confirmed pay-in event arrives, `salary` shall record one `salary_payments` row, credit the `salary` ledger, and enqueue a split job.
- **E02-REQ-08 (OKR-1, OKR-2) — Concurrency & simulation:** WHEN concurrent debits or 5x concurrent pay-in webhooks run against PostgreSQL, `pytest` shall prove 0 overdrafts, 0 cache drift, and 1 credit.

## Story Coverage Matrix

| Story | Chunky Vertical Slice | Requirements Covered | Binding Invariants | OKRs Moved |
| --- | --- | --- | --- | --- |
| **S1** | Pure-Python `Money`/`ledger_rules`, immutable PostgreSQL ledger, row locks & reversals | E02-REQ-01, E02-REQ-02, E02-REQ-03, E02-REQ-04, E02-REQ-08 | INV-1, INV-2, INV-3, INV-4, INV-5, INV-13 | OKR-1 |
| **S2** | `PaymentProvider` Flutterwave port, virtual account provisioning, signed webhook & `simulate_pay_in()` | E02-REQ-05, E02-REQ-06, E02-REQ-07, E02-REQ-08 | INV-1, INV-5, INV-13 | OKR-1, OKR-2, OKR-3, OKR-4 |

## Done when

- Real-Postgres concurrency tests prove two simultaneous full-balance debits yield exactly one success and `verify_account` detects cache tampering (`OKR-1`, `INV-3`, `INV-4`).
- `POST /salary-account` idempotently provisions a Flutterwave test-mode virtual account for KYC-approved users (`OKR-3`, `INV-13`).
- Five concurrent `POST /webhooks/payments` deliveries (and `simulate_pay_in()`) produce exactly one `salary_payments` row and one ledger credit (`OKR-2`, `INV-5`).

## Boundaries

- Non-goal: Expected salary date configuration (owned by `E03`), split execution engine (owned by `E04`), and admin pay-in endpoint (owned by `E06`).
- Touch point: `PaymentProvider` (Flutterwave test mode) — collection account provisioning, webhooks, pay-in simulation; owner: `epic-salary-collection-ledger`.

## References

- parent — _bmad-output/initiative-paysplit/initiative-paysplit.md, section Capabilities
- prd — _bmad-output/initiative-paysplit/prd-paysplit/prd-paysplit.md, section Epic map (E02)
- companion — _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md, section Invariants and decisions (AD-1, AD-2, AD-3, AD-4)
- spec — docs/PaySplit Backend Master Build Specification for AI Agents.md, section 10 (E3, E5)

## Notes

- Decision: 2026-12-07 — `E02` S2 introduces the `jobs` table enqueue baseline so confirmed pay-ins can enqueue split jobs without forward-depending on `E04` worker sweeps.
