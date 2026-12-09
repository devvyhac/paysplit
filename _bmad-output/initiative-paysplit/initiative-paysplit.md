---
type: initiative
title: "PaySplit — Backend API & Core Engine"
okrs:
  - OKR-1
  - OKR-2
  - OKR-3
  - OKR-4
  - OKR-5
sources:
  - _bmad-output/initiative-paysplit/prd-paysplit/prd-paysplit.md
  - _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md
  - docs/PaySplit Backend Master Build Specification for AI Agents.md
companions:
  - _bmad-output/initiative-paysplit/prd-paysplit/prd-paysplit.md
  - _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md
risk: high
---

# PaySplit — Backend API & Core Engine

## Description

PaySplit delivers a 3-day Backend API and Core Engine (no UI) that provisions a dedicated virtual **Salary Collection Account** per KYC-verified Nigerian salaried employee and deterministically routes confirmed salary in priority order into internal **Wallets** and external **Beneficiaries**, backed by an immutable double-entry ledger. It reconciles [prd-paysplit.md](_bmad-output/initiative-paysplit/prd-paysplit/prd-paysplit.md), [arch-spine-paysplit.md](_bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md), and [PaySplit Backend Master Build Specification for AI Agents.md](docs/PaySplit%20Backend%20Master%20Build%20Specification%20for%20AI%20Agents.md) into six capability epics (`E01`–`E06`) absorbing Master Spec `E0`–`E13`.

## Outcome

Verified salaried employees configure priority split rules and receive automated or manual (`Run Now`) salary allocations with 100% ledger balance accuracy (`OKR-1`), zero duplicate payouts (`OKR-2`), and live sandbox-backed APIs (`OKR-3`, `OKR-4`, `OKR-5`).

## OKRs

| ID | Measure | Baseline | Passable | Good | Excellent | How Measured | Owning Children |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-1 | Ledger zero-sum & balance reconciliation accuracy across all test and sandbox runs | Greenfield | 100% balanced (`SUM(entries) == 0`) with 0 negative balances | 100% balanced + automated reconciliation job detects 0 mismatches | 100% balanced + property-based tests & concurrent stress tests pass | `pytest` + reconciliation job at submission | E02, E04 |
| OKR-2 | Duplicate salary splits or duplicate beneficiary payouts on webhook/retry replay | Greenfield | 0 duplicate splits or payouts on sequential retries | 0 duplicates under concurrent webhook/retry replay tests | 0 duplicates + verified `verify_transfer()` recovery from ambiguous timeouts | Integration & concurrency tests at submission | E02, E04 |
| OKR-3 | P0 + P1 backend capabilities working end-to-end against real sandboxes (no mocks) | Greenfield | 100% of P0 flows live on free-tier URL | 100% of P0 + P1 flows live with demo & OpenAPI | P0 + P1 + P2 stretch items live with full observability | Live URL + 3–5 min demo at submission | E01, E02, E03, E04, E05, E06 |
| OKR-4 | Backend security & KYC gating enforcement | Greenfield | 0 unauthenticated/unauthorized leaks; KYC gates all disbursements | Encrypted PII at rest, masked responses, raw-body webhook sigs, audit logs | Rate limiting + `mypy` core clean + zero high-severity findings | Automated security tests + code review at submission | E01, E02, E03, E04, E05, E06 |
| OKR-5 | API usability & assessment documentation completeness | Greenfield | Live OpenAPI spec + README + tool-choice writeup | Curated OpenAPI with error schemas/examples + Postman/curl collection | Frontend/mobile team can integrate without asking clarifying questions | Judge review & post-submission interview | E01, E02, E03, E04, E05, E06 |

## Capabilities

| ID | Capability / Workstream | Owning Children | OKRs Moved |
| --- | --- | --- | --- |
| CAP-1 | Identity, Auth, Nigeria KYC & Backend Eligibility Gating (absorbs Master Spec `E0`, `E1`, `E2`, `E12`) | E01 | OKR-3, OKR-4, OKR-5 |
| CAP-2 | Virtual Salary Collection Account & Double-Entry Ledger Core (absorbs Master Spec `E3`, `E5`) | E02 | OKR-1, OKR-2, OKR-3, OKR-4 |
| CAP-3 | Wallets, Beneficiaries & Priority Split Rules Management (absorbs Master Spec `E4`) | E03 | OKR-3, OKR-4, OKR-5 |
| CAP-4 | Deterministic Split Execution, Idempotent Transfers & Reconciliation (absorbs Master Spec `E6`, `E7`, `E11`) | E04 | OKR-1, OKR-2, OKR-3, OKR-4 |
| CAP-5 | Balances, Transaction History, Receipts, Statements & Notifications (absorbs Master Spec `E8`, `E9`) | E05 | OKR-3, OKR-5 |
| CAP-6 | Admin Inspection API & Sandbox Test Pay-In Flow (absorbs Master Spec `E10`, `E13`) | E06 | OKR-3, OKR-4, OKR-5 |

## Invariants

- **INV-1 — Integer money:** PaySplit shall store and calculate all monetary amounts as integer minor units (`kobo`) with an explicit `currency` (`NGN`), never floating-point numbers.
- **INV-2 — Double-entry balance:** PaySplit shall record every financial movement as a balanced double-entry ledger transaction whose immutable entries sum to `0`.
- **INV-3 — Ledger-derived balances:** PaySplit shall derive every **Salary Collection Account** and **Wallet** balance from ledger entries, updating any cached balance atomically within the same database transaction.
- **INV-4 — Non-negative balances:** IF a debit would reduce a **Salary Collection Account** or **Wallet** balance below `0`, THEN PaySplit shall reject the transaction under row-level locking.
- **INV-5 — Idempotent money events:** PaySplit shall enforce unique idempotency keys on provider events, salary payments, split executions, and external transfers.
- **INV-6 — Uncertain is not failed:** IF a transfer times out or returns an ambiguous response, THEN PaySplit shall hold it in `processing` until reconciled.
- **INV-7 — No state regression:** IF a transaction or transfer reaches a finalized state (`success`, `failed`, `reversed`), THEN PaySplit shall reject any transition backward to a non-final state.
- **INV-8 — Backend KYC gating:** WHILE a user's KYC status is not `approved`, PaySplit shall block rule activation, split execution, external transfers, and Wallet-to-salary movements on the backend.
- **INV-9 — Single rule per destination:** PaySplit shall permit at most one non-deleted **Split Rule** per **Wallet** or **Beneficiary**.
- **INV-10 — Percentage base:** PaySplit shall calculate every percentage **Split Rule** against the original confirmed salary amount (`floor(base * basis_points / 10000)`), never against the shrinking remainder.
- **INV-11 — All-or-nothing rule execution:** IF remaining available salary is less than a rule's requested amount, THEN PaySplit shall record that rule as `skipped` (`insufficient_funds`) and continue evaluating lower-priority rules.
- **INV-12 — Remainder retention:** PaySplit shall retain any unallocated salary remainder in the user's **Salary Collection Account**.
- **INV-13 — Real sandbox integrations:** PaySplit shall integrate real provider sandboxes behind vendor-agnostic ports while keeping the core split engine and ledger free of provider SDK imports.
- **INV-14 — Secrets and PII protection:** PaySplit shall encrypt sensitive identifiers (`BVN`, `NIN`, account numbers) at rest, mask them in API responses, and omit secrets and PII from logs.

## Done when

- All P0 and targeted P1 flows run live on a free-tier URL against real sandbox providers (`Didit`, `Flutterwave`, `Resend`) with `OKR-3` verified via a 3–5 minute end-to-end demo.
- Real-Postgres `pytest` suite (including concurrency, property-based split/ledger tests, and webhook replay) passes with zero negative balances, zero duplicate payouts, and zero reconciliation mismatches (`OKR-1`, `OKR-2`, `INV-1`–`INV-12`).
- Automated route-enumeration and cross-user IDOR security tests pass with encrypted PII, masked responses, raw-body webhook signatures, and append-only audit logs (`OKR-4`, `INV-8`, `INV-14`).
- `ruff` and `mypy` (strict on `core/`) pass cleanly in CI (`OKR-4`, `INV-13`).
- Curated `openapi.json`, Postman/curl collection, `README.md`, and tool-choice writeup enable client integration without clarifying questions (`OKR-5`).

## Boundaries

- Non-goal: Linking existing personal bank accounts as an alternative salary funding method or debiting external user bank accounts.
- Non-goal: Non-salary incoming payment types, manual external funding of Wallets, or direct external withdrawals from Wallets.
- Non-goal: Sender-specific or minimum-incoming-amount split conditions, weekly/arbitrary schedules, or auto-sweeping unallocated remainder.
- Non-goal: Investment, lending, credit products, or any web, mobile, or admin frontend UI code.
- Touch point: `VerificationProvider` (Didit sandbox) — Nigeria BVN/NIN + liveness & webhooks; owner: `epic-identity-onboarding-kyc`.
- Touch point: `PaymentProvider` (Flutterwave test mode) — virtual collection accounts, bank resolution, transfers, webhooks, pay-in simulation; owner: `epic-salary-collection-ledger` (transfers consumed by `epic-split-execution-disbursements`).
- Touch point: `EmailProvider` (Resend free tier) — verification, password reset, and lifecycle transactional emails; owner: `epic-identity-onboarding-kyc` (port foundation), extended by `epic-visibility-statements-notifications`.
- Touch point: `Sentry` (free tier) & `Render` / `Neon` (free tier) — error tracking, hosting, and managed PostgreSQL; owner: `epic-identity-onboarding-kyc` (baseline), finalized in `epic-admin-portal-test-payins`.

## References

- prd — _bmad-output/initiative-paysplit/prd-paysplit/prd-paysplit.md, section Capabilities Matrix & Epic map
- companion — _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md, section Invariants and decisions & Capability map
- spec — docs/PaySplit Backend Master Build Specification for AI Agents.md, section 10 Epics and stories

## Notes

- Decision: 2026-12-07 — Adopted `prd-paysplit.md` `E01`–`E06` as the initiative's six epics and mapped Master Spec `E0`–`E13` into them per `arch-spine-paysplit.md` Capability map, folding `E0` (setup), `E12` (security/observability), and `E13` (docs/deployment) into the owning journey epics.
- Decision: 2026-12-07 — Resolved `prd-paysplit.md` Epic map `*TBD*` OKR placeholders for `E02`–`E06` using the PRD `Capabilities Matrix` and `OKRs` table (`OKR-1`: E02, E04; `OKR-2`: E02, E04; `OKR-3`–`OKR-5`: E01–E06).
- Decision: 2026-12-08 — Switched `VerificationProvider` sandbox from Dojah to Didit (`https://verification.didit.me`) because Dojah's 24-hour account review window threatens the 3-day project deadline, whereas Didit's test sandbox is immediately available upon account creation.
- Source conflict: `prd-paysplit.md` (`OQ-1`) leaves sandbox providers and free-tier host open, whereas `arch-spine-paysplit.md` commits to Flutterwave (test mode), Didit (sandbox), Resend (free tier), Sentry (free tier), Render, and Neon.
- Source conflict: Master Spec `E1-S2` (in `E01`) depends on `E9-S1` (`EmailProvider`, mapped to `E05` in Master Spec and `arch-spine-paysplit.md` Contract index), and `E02` pay-in dispatch uses `jobs` (`E11-S1`, mapped to `E04`). Resolved provisionally by placing `EmailProvider` port + minimal sender in `E01` (extended by `E05` outbox/templates) and `jobs` table/enqueue baseline in `E02` (extended by `E04` worker sweeps).
- Assumption: Equal-priority split rules break ties by `created_at` ascending (`OQ-3`, Master Spec Section 8.1).
- Open question: Confirm Flutterwave test mode support for Wallet-to-salary internal movement (`OQ-2`, P1; owner: Backend Engineer before `E03`/`E04`).
- Open question: Confirm tiered `transaction_limits` kobo caps for per-transfer, daily, and monthly limits (`OQ-4`; owner: Product / Backend before `E01`/`E04`).
- Open question: Confirm whether P2 PDF statements/receipts (`OQ-5`) remain deferred or fit the 3-day timebox (owner: Backend Engineer before `E05`).
