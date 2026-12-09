---
type: epic
title: "E04: Split Execution & Disbursements"
parent: initiative-paysplit
covers:
  - CAP-4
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
  - INV-6
  - INV-7
  - INV-8
  - INV-10
  - INV-11
  - INV-12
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
  - epic-salary-collection-ledger
  - epic-wallets-beneficiaries-rules
refined: true
risk: high
---

# E04: Split Execution & Disbursements

## Description

Delivers the pure deterministic **Split Engine** (`plan_split`), automatic and manual (`Run Now` + preview) split executions, idempotent external **Transfer** state machine (`pending -> processing -> success | failed | reversed`), webhook/polling recovery, `FOR UPDATE SKIP LOCKED` background worker, and reconciliation engine (absorbing Master Spec `E6`, `E7`, and `E11`).

## Outcome

A confirmed salary splits at most once in priority order without exceeding available funds, allocates wallets atomically, never double-pays a beneficiary on retry, and reconciles uncertain transfers (`OKR-1`, `OKR-2`).

## OKRs

| ID | Measure | Baseline | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-1 | Ledger zero-sum & balance reconciliation accuracy | Greenfield | 100% balanced (`SUM(entries) == 0`), 0 negative balances | 100% balanced + reconciliation detects 0 mismatches | Property-based & concurrent stress tests pass | Property & reconciliation tests | S1, S2, S3 |
| OKR-2 | Duplicate salary splits or payouts on webhook/retry replay | Greenfield | 0 duplicates on sequential retries | 0 duplicates under concurrent replay | 0 duplicates + `verify_transfer()` recovery | 10x trigger & timeout tests | S1, S2, S3 |
| OKR-3 | P0 + P1 backend capabilities live against real sandboxes | Greenfield | 100% of P0 flows live | 100% of P0 + P1 flows live | P0 + P1 + P2 stretch live | Live Flutterwave transfer tests | S1, S2, S3 |
| OKR-4 | Backend security & KYC gating enforcement | Greenfield | `assert_can_disburse` gates splits & transfers | Audit logs on splits & transfers | `mypy` core clean | Auth & gating tests | S1, S2 |

## Invariants

- **INV-1 — Integer money:** PaySplit shall store and calculate all monetary amounts as integer minor units (`kobo`) with an explicit `currency` (`NGN`), never floating-point numbers.
- **INV-2 — Double-entry balance:** PaySplit shall record every financial movement as a balanced double-entry ledger transaction whose immutable entries sum to `0`.
- **INV-3 — Ledger-derived balances:** PaySplit shall derive every **Salary Collection Account** and **Wallet** balance from ledger entries, updating any cached balance atomically within the same database transaction.
- **INV-4 — Non-negative balances:** IF a debit would reduce a **Salary Collection Account** or **Wallet** balance below `0`, THEN PaySplit shall reject the transaction under row-level locking.
- **INV-5 — Idempotent money events:** PaySplit shall enforce unique idempotency keys on provider events, salary payments, split executions, and external transfers.
- **INV-6 — Uncertain is not failed:** IF a transfer times out or returns an ambiguous response, THEN PaySplit shall hold it in `processing` until reconciled.
- **INV-7 — No state regression:** IF a transaction or transfer reaches a finalized state (`success`, `failed`, `reversed`), THEN PaySplit shall reject any transition backward to a non-final state.
- **INV-8 — Backend KYC gating:** WHILE a user's KYC status is not `approved`, PaySplit shall block rule activation, split execution, external transfers, and Wallet-to-salary movements on the backend.
- **INV-10 — Percentage base:** PaySplit shall calculate every percentage **Split Rule** against the original confirmed salary amount (`floor(base * basis_points / 10000)`), never against the shrinking remainder.
- **INV-11 — All-or-nothing rule execution:** IF remaining available salary is less than a rule's requested amount, THEN PaySplit shall record that rule as `skipped` (`insufficient_funds`) and continue evaluating lower-priority rules.
- **INV-12 — Remainder retention:** PaySplit shall retain any unallocated salary remainder in the user's **Salary Collection Account**.
- **INV-13 — Real sandbox integrations:** PaySplit shall integrate real provider sandboxes behind vendor-agnostic ports while keeping the core split engine and ledger free of provider SDK imports.

## Requirements

- **E04-REQ-01 — Pure split engine:** WHEN `plan_split` evaluates active rules, `core` shall sort by `(priority, created_at)`, floor percentages on `base_amount`, skip on `insufficient_funds`, and retain remainder.
- **E04-REQ-02 — Atomic execution & wallet posting:** WHEN a split runs for a `salary_payment_id`, `splits` shall insert one unique `split_executions` row, snapshot items, and post wallet ledger credits.
- **E04-REQ-03 (OKR-4) — Preview & Run Now:** WHEN a verified user calls `POST /splits/preview` or `POST /splits/run-now`, `splits` shall preview without saving or split an unsplit payment once.
- **E04-REQ-04 (OKR-3) — Reserve & send transfer:** WHEN a beneficiary item is allocated, `transfers` shall reserve `salary -> pending_payout` with a unique `reference` before calling `PaymentProvider.transfer()`.
- **E04-REQ-05 — Uncertain transfer recovery:** IF `PaymentProvider.transfer()` times out or returns 5xx, THEN `transfers` shall stay in `processing`, log a `timeout` attempt, and enqueue `verify_transfer()`.
- **E04-REQ-06 — Settlement & no regression:** WHEN a transfer webhook or `verify_transfer()` settles `success`, `failed`, or `reversed`, `transfers` shall post settle/reversal entries and recompute execution status.
- **E04-REQ-07 — Wallet-to-salary movement (P1):** WHEN a verified user calls `POST /wallets/{id}/move-to-salary` with `Idempotency-Key`, `transfers` shall post an internal `wallet -> salary` ledger move if supported.
- **E04-REQ-08 — Worker sweeps & reconciliation:** WHEN the `FOR UPDATE SKIP LOCKED` worker runs, `scheduler` shall sweep missed splits, stuck `processing` transfers, and ledger/provider mismatches.
- **E04-REQ-09 (OKR-1, OKR-2) — Property & concurrency proofs:** WHEN property, concurrency, and timeout tests run, `pytest` shall prove zero-sum math, 1 execution under 10x triggers, and 1 payout on timeout recovery.

## Story Coverage Matrix

| Story | Chunky Vertical Slice | Requirements Covered | Binding Invariants | OKRs Moved |
| --- | --- | --- | --- | --- |
| **S1** | Pure `plan_split` engine, automatic/manual execution, `Run Now` & atomic wallet allocations | E04-REQ-01, E04-REQ-02, E04-REQ-03, E04-REQ-09 | INV-1, INV-2, INV-5, INV-8, INV-10, INV-11, INV-12, INV-13 | OKR-1, OKR-2, OKR-3, OKR-4 |
| **S2** | Idempotent beneficiary transfers, `processing` timeout handling, webhook settlement & wallet-to-salary | E04-REQ-04, E04-REQ-05, E04-REQ-06, E04-REQ-07, E04-REQ-09 | INV-2, INV-3, INV-4, INV-5, INV-6, INV-7, INV-8, INV-13 | OKR-1, OKR-2, OKR-3, OKR-4 |
| **S3** | Postgres `FOR UPDATE SKIP LOCKED` worker, split/transfer verification sweeps & reconciliation job | E04-REQ-08, E04-REQ-09 | INV-2, INV-3, INV-5, INV-6 | OKR-1, OKR-2, OKR-3 |

## Done when

- Property-based tests prove `sum(allocations) + remaining == available_amount`, and 10x concurrent split triggers produce 1 `split_executions` row (`OKR-1`, `OKR-2`, `INV-5`, `INV-10`–`INV-12`).
- Simulated transfer timeout followed by `verify_transfer()` confirmation results in exactly 1 payout and final `success` without backward state regression (`OKR-2`, `INV-6`, `INV-7`).
- `FOR UPDATE SKIP LOCKED` worker sweeps missed splits, resolves stuck `processing` transfers, and detects seeded reconciliation mismatches (`OKR-1`, `OKR-3`).

## Boundaries

- Non-goal: Provider transfer fees (`E7-S9`, P2) and upcoming salary/split reminders (`E11-S5`, P2) unless P0+P1 finish early.
- Non-goal: Customer-facing read models and notifications (owned by `E05`) and admin HTTP endpoints (owned by `E06`).
- Touch point: `PaymentProvider` (Flutterwave test mode) — transfers and `verify_transfer()`; owner: `epic-salary-collection-ledger`.

## References

- parent — _bmad-output/initiative-paysplit/initiative-paysplit.md, section Capabilities
- prd — _bmad-output/initiative-paysplit/prd-paysplit/prd-paysplit.md, section Epic map (E04)
- companion — _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md, section Invariants and decisions (AD-1, AD-2, AD-3, AD-4, AD-5, AD-8)
- spec — docs/PaySplit Backend Master Build Specification for AI Agents.md, section 10 (E6, E7, E11)

## Notes

- Open question: Confirm Flutterwave test mode support for Wallet-to-salary internal movement (`OQ-2`, P1).
