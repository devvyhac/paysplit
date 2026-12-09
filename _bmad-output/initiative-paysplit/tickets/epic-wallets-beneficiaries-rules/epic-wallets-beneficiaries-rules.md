---
type: epic
title: "E03: Wallets, Beneficiaries & Split Rules"
parent: initiative-paysplit
covers:
  - CAP-3
okrs:
  - OKR-3
  - OKR-4
  - OKR-5
invariants:
  - INV-1
  - INV-8
  - INV-9
  - INV-14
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
  - epic-salary-collection-ledger
refined: true
status: done
risk: medium
---

# E03: Wallets, Beneficiaries & Split Rules

## Description

Delivers CRUD APIs for purpose-based **Wallets** (backed by zero-balance ledger accounts), external **Beneficiaries** (with bank list, simulated account-name resolution, and encrypted account numbers), priority-ordered **Split Rules** (max 1 non-deleted per destination), and expected salary date configuration (absorbing Master Spec `E4` and `E5-S5`).

## Outcome

Customers configure wallets, resolved beneficiaries, and priority split rules (with unverified users restricted to drafts) while preserving historical records (`OKR-3`, `OKR-4`, `OKR-5`).

## OKRs

| ID | Measure | Baseline | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-3 | Simulator-mode bank listing and account resolution | Greenfield | Bank list and supported account resolve | Unsupported account inputs return actionable errors | — | Authenticated PaySplit simulator API checks | S1, S2 |
| OKR-4 | Backend security & KYC gating enforcement | Greenfield | Unverified users blocked from rule activation | Encrypted beneficiary account numbers, masked DTOs, audit logs | Zero IDOR leaks across destinations/rules | Auth & masking tests | S1, S2 |
| OKR-5 | API usability & assessment documentation completeness | Greenfield | OpenAPI schemas & error codes | Save-and-create-rule flow metadata | Client integration without questions | OpenAPI & integration tests | S1, S2 |

## Invariants

- **INV-1 — Integer money:** PaySplit shall store and calculate all monetary amounts as integer minor units (`kobo`) with an explicit `currency` (`NGN`), never floating-point numbers.
- **INV-8 — Backend KYC gating:** WHILE a user's KYC status is not `approved`, PaySplit shall block rule activation, split execution, external transfers, and Wallet-to-salary movements on the backend.
- **INV-9 — Single rule per destination:** PaySplit shall permit at most one non-deleted **Split Rule** per **Wallet** or **Beneficiary**.
- **INV-14 — Secrets and PII protection:** PaySplit shall encrypt sensitive identifiers (`BVN`, `NIN`, account numbers) at rest, mask them in API responses, and omit secrets and PII from logs.

## Requirements

- **E03-REQ-01 — Wallets CRUD & protection:** WHEN a user creates a **Wallet**, `wallets` shall create a zero-balance `wallet` ledger account and block deletion when balance > 0 or pending tx exists.
- **E03-REQ-02 (OKR-3) — Bank list & account resolution:** WHEN an authenticated customer lists banks or resolves a beneficiary account, PaySplit shall return simulator bank or account details, or an actionable error.
- **E03-REQ-03 (OKR-4) — Beneficiaries CRUD & PII masking:** WHEN a user creates, updates, or soft-removes a **Beneficiary**, `beneficiaries` shall encrypt the account number, mask responses, and preserve history.
- **E03-REQ-04 (OKR-5) — Split rules CRUD & uniqueness:** WHEN a user creates a **Split Rule**, `rules` shall validate priority `1–10`, positive fixed or `1–10000` bps, and max 1 non-deleted rule per destination.
- **E03-REQ-05 — Rule lifecycle & KYC gate:** WHEN a user activates, pauses, resumes, edits, or soft-deletes a rule, `rules` shall enforce `assert_can_disburse` on activation and audit mutations.
- **E03-REQ-06 — Expected salary date (P1):** WHEN a user sets `expected_salary_day` (`1–31`), `users` shall compute the next expected date with month-end fallback without triggering financial actions.

## Story Coverage Matrix

| Story | Chunky Vertical Slice | Requirements Covered | Binding Invariants | OKRs Moved |
| --- | --- | --- | --- | --- |
| **S1** | Wallets CRUD + ledger account, simulator bank list/account resolution & encrypted Beneficiaries CRUD | E03-REQ-01, E03-REQ-02, E03-REQ-03 | INV-1, INV-14 | OKR-3, OKR-4, OKR-5 |
| **S2** | Priority Split Rules CRUD/lifecycle, DB 1-rule-per-destination constraint & expected salary date | E03-REQ-04, E03-REQ-05, E03-REQ-06 | INV-1, INV-8, INV-9 | OKR-3, OKR-4, OKR-5 |

## Done when

- Creating a wallet creates its zero-balance `wallet` ledger account, and deleting a non-zero wallet is rejected (`INV-1`, `OKR-3`).
- `GET /banks` and `POST /beneficiaries/resolve` return the simulator bank catalog and a deterministic resolved account for a supported synthetic fixture, and beneficiary account numbers are encrypted at rest and masked in responses (`INV-14`, `OKR-4`).
- DB unique constraint blocks a second non-deleted rule on the same destination, and unverified users cannot activate rules (`INV-8`, `INV-9`, `OKR-4`).

## Boundaries

- Non-goal: Wallet target progress UI/metrics (`E4-S2`, P2) and Wallet-to-salary movement endpoint (owned by `E04`).
- Touch point: `PaymentProvider` supplies the simulator bank list and account resolution.
- Deferred work: The backend payment integration owner will verify bank listing and account resolution through the authenticated PaySplit API when a live gateway is selected. Record provider-specific success and error evidence before accepting that gateway. The [retrospective](epic-wallets-beneficiaries-rules-retrospective.md) preserves the Flutterwave sandbox results.

## Notes

- Decision: 2026-12-09 — Accept simulator-mode bank listing and beneficiary account resolution for this release. Defer gateway acceptance for Paystack, Flutterwave, Monnify, and any other live provider. Source: delivery scope and commit `6d8786c`.

## References

- parent — _bmad-output/initiative-paysplit/initiative-paysplit.md, section Capabilities
- prd — _bmad-output/initiative-paysplit/prd-paysplit/prd-paysplit.md, section Epic map (E03)
- companion — _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md, section Invariants and decisions (AD-2, AD-3, AD-6)
- spec — docs/PaySplit Backend Master Build Specification for AI Agents.md, section 10 (E4, E5-S5)
