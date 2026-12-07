---
type: epic
title: "E05: Visibility, Statements & Notifications"
parent: initiative-paysplit
covers:
  - CAP-5
okrs:
  - OKR-3
  - OKR-5
invariants:
  - INV-3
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
  - epic-salary-collection-ledger
  - epic-split-execution-disbursements
refined: true
risk: medium
---

# E05: Visibility, Statements & Notifications

## Description

Delivers ledger-derived balances, dashboard summary, filtered transaction history, JSON receipts, reconciled CSV statements, user data export, and transactional outbox notifications/emails via `EmailProvider` (absorbing Master Spec `E8` and `E9`).

## Outcome

Customers inspect accurate ledger-derived balances, receipts, and CSV statements and receive non-duplicate PII-safe email and in-app notifications (`OKR-3`, `OKR-5`).

## OKRs

| ID | Measure | Baseline | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-3 | P0 + P1 backend capabilities live against real sandboxes | Greenfield | 100% of P0 flows live | 100% of P0 + P1 flows live | P0 + P1 + P2 stretch live | Integration & Resend sandbox tests | S1, S2 |
| OKR-5 | API usability & assessment documentation completeness | Greenfield | Live OpenAPI spec | Curated schemas/examples for read endpoints | Client teams integrate without questions | OpenAPI & integration tests | S1, S2 |

## Invariants

- **INV-3 — Ledger-derived balances:** PaySplit shall derive every **Salary Collection Account** and **Wallet** balance from ledger entries, updating any cached balance atomically within the same database transaction.
- **INV-14 — Secrets and PII protection:** PaySplit shall encrypt sensitive identifiers (`BVN`, `NIN`, account numbers) at rest, mask them in API responses, and omit secrets and PII from logs.

## Requirements

- **E05-REQ-01 — Balances & dashboard:** WHEN a user queries `GET /balances` or `GET /dashboard`, `statements` shall return ledger-derived balances and split summaries excluding pending/failed items from success totals.
- **E05-REQ-02 — Transaction history & receipts:** WHEN a user queries `GET /transactions`, `/transactions/{id}`, or `/receipt`, `statements` shall return filtered history, accurate `processing` status, and authoritative JSON receipts.
- **E05-REQ-03 — CSV statements & data export (P1):** WHEN a user requests `GET /statements?format=csv` or `GET /me/export`, `statements` shall return ledger-reconciled CSV totals and masked personal data.
- **E05-REQ-04 — Transactional outbox notifications:** WHEN lifecycle events occur (welcome, KYC result, salary received, split completed, failed transfer, receipt), services shall enqueue deduplicated outbox email/in-app jobs.
- **E05-REQ-05 — In-app notifications & PII safety:** WHEN a user lists or marks notifications read, `notifications` shall scope to `current_user` and omit full identity or account numbers.
- **E05-REQ-06 (OKR-3, OKR-5) — Reconciliation & outbox proofs:** WHEN statement and outbox tests run, `pytest` shall prove opening + movements == closing and zero lost or duplicate notifications.

## Story Coverage Matrix

| Story | Chunky Vertical Slice | Requirements Covered | Binding Invariants | OKRs Moved |
| --- | --- | --- | --- | --- |
| **S1** | Balances, dashboard, filtered transaction history, JSON receipts, CSV statements & data export | E05-REQ-01, E05-REQ-02, E05-REQ-03, E05-REQ-06 | INV-3, INV-14 | OKR-3, OKR-5 |
| **S2** | Transactional outbox email templates (`EmailProvider`) & PII-safe in-app notifications | E05-REQ-04, E05-REQ-05, E05-REQ-06 | INV-14 | OKR-3, OKR-5 |

## Done when

- API balances match ledger entry sums, CSV statement totals satisfy `opening + movements == closing`, and uncertain `processing` transfers are never shown as failed (`INV-3`, `OKR-3`).
- Outbox email and in-app notification jobs fire once per event with zero full identity/account numbers in payloads (`INV-14`, `OKR-3`).

## Boundaries

- Non-goal: PDF statements/receipts (`OQ-5`, P2), notification preferences (`E9-S5`, P2), and monthly summary/security-alert emails (P2) unless time remains.
- Touch point: `EmailProvider` (Resend free tier) — transactional HTML/text templates; port foundation owned by `epic-identity-onboarding-kyc`.

## References

- parent — _bmad-output/initiative-paysplit/initiative-paysplit.md, section Capabilities
- prd — _bmad-output/initiative-paysplit/prd-paysplit/prd-paysplit.md, section Epic map (E05)
- companion — _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md, section Invariants and decisions (AD-2, AD-4, AD-6, AD-8)
- spec — docs/PaySplit Backend Master Build Specification for AI Agents.md, section 10 (E8, E9)

## Notes

- Open question: Confirm whether P2 PDF statements/receipts (`OQ-5`) remain deferred or fit the 3-day timebox.
