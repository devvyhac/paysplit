---
type: epic
title: "E01: Identity, Onboarding & KYC Gating"
parent: initiative-paysplit
covers:
  - CAP-1
okrs:
  - OKR-3
  - OKR-4
  - OKR-5
invariants:
  - INV-8
  - INV-13
  - INV-14
sources:
  - _bmad-output/initiative-paysplit/initiative-paysplit.md
  - _bmad-output/initiative-paysplit/prd-paysplit/prd-paysplit.md
  - _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md
  - docs/PaySplit Backend Master Build Specification for AI Agents.md
companions:
  - _bmad-output/initiative-paysplit/prd-paysplit/prd-paysplit.md
  - _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md
after: []
status: done
refined: true
risk: high
---

# E01: Identity, Onboarding & KYC Gating

## Description

Delivers the runnable project baseline, registration, email verification, rotating JWT auth, password reset, Nigeria KYC (`BVN`/`NIN` + liveness via `VerificationProvider`), encrypted PII, audit logging, and backend `assert_can_disburse` gating (absorbing Master Spec `E0`, `E1`, `E2`, and `E12` baseline).

## Outcome

Unverified customers register, verify email, and complete Didit sandbox KYC so `assert_can_disburse` unlocks financial actions while blocking unauthorized or unverified access (`OKR-3`, `OKR-4`).

## OKRs

| ID | Measure | Baseline | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-3 | P0 + P1 backend capabilities working end-to-end against real sandboxes | Greenfield | 100% of P0 flows live | 100% of P0 + P1 flows live | P0 + P1 + P2 stretch live | Live sandbox smoke tests | S1, S2 |
| OKR-4 | Backend security & KYC gating enforcement | Greenfield | 0 unauthenticated/unauthorized leaks; KYC gates disbursements | Encrypted PII, masked responses, raw-body webhook sigs, audit logs | Rate limiting + `mypy` core clean + 0 high-severity findings | Route-enumeration & IDOR tests | S1, S2 |
| OKR-5 | API usability & assessment documentation completeness | Greenfield | Live OpenAPI spec + README + tool-choice writeup | Curated OpenAPI with error schemas/examples | Client teams integrate without clarifying questions | `/openapi.json` & Swagger review | S1, S2 |

## Invariants

- **INV-8 — Backend KYC gating:** WHILE a user's KYC status is not `approved`, PaySplit shall block rule activation, split execution, external transfers, and Wallet-to-salary movements on the backend.
- **INV-13 — Real sandbox integrations:** PaySplit shall integrate real provider sandboxes behind vendor-agnostic ports while keeping the core split engine and ledger free of provider SDK imports.
- **INV-14 — Secrets and PII protection:** PaySplit shall encrypt sensitive identifiers (`BVN`, `NIN`, account numbers) at rest, mask them in API responses, and omit secrets and PII from logs.

## Requirements

- **E01-REQ-01 — Project baseline & registration:** WHEN a customer registers with email and matching strong password, the auth service shall store an argon2 hash and send a verification token.
- **E01-REQ-02 — Rotating sessions & password reset:** WHEN a user verifies email, logs in, refreshes, or resets password, the auth service shall rotate hashed refresh tokens and audit the event.
- **E01-REQ-03 — Route protection & rate limits:** IF an unauthenticated or rate-limited caller hits auth or protected routes, THEN the API shall enforce route dependencies or return `429` with `Retry-After`.
- **E01-REQ-04 — Profile & phone setup:** WHEN an email-verified user submits country and phone, the profile service shall validate country-specific phone format and persist `user_profiles`.
- **E01-REQ-05 (OKR-3) — Didit KYC identity & liveness:** WHEN a verified user submits `BVN` or `NIN` and liveness via `VerificationProvider`, the KYC service shall encrypt identifiers and mask API responses.
- **E01-REQ-06 — KYC webhook & status mapping:** WHEN Didit delivers a signed webhook or status poll, the KYC service shall record `kyc_events` and approve only after identity and liveness pass.
- **E01-REQ-07 — Backend eligibility gating:** WHILE a user's KYC status is not `approved`, `assert_can_disburse` shall reject restricted financial actions with `403` and enforce seeded `transaction_limits`.
- **E01-REQ-08 (OKR-5) — Onboarding resumption:** WHEN a client queries `GET /kyc/status`, the KYC service shall return the current step and next action for resumption.
- **E01-REQ-09 — Security & IDOR isolation:** PaySplit shall enforce Pydantic `extra="forbid"` validation, security headers, CORS allow-list, and cross-user IDOR isolation on every customer route.
- **E01-REQ-10 (OKR-4) — Security verification:** WHEN automated security tests run, `pytest` shall verify zero unprotected non-public routes, zero PII leaks in logs/responses, and green CI.

## Story Coverage Matrix

| Story | Chunky Vertical Slice | Requirements Covered | Binding Invariants | OKRs Moved |
| --- | --- | --- | --- | --- |
| **S1** | Project baseline, rotating JWT auth, email verification, password reset & security tests | E01-REQ-01, E01-REQ-02, E01-REQ-03, E01-REQ-09, E01-REQ-10 | INV-13, INV-14 | OKR-3, OKR-4, OKR-5 |
| **S2** | Profile setup, Didit BVN/NIN + liveness KYC, signed webhook & `assert_can_disburse` gating | E01-REQ-04, E01-REQ-05, E01-REQ-06, E01-REQ-07, E01-REQ-08, E01-REQ-10 | INV-8, INV-13, INV-14 | OKR-3, OKR-4, OKR-5 |

## Done when

- `uv run pytest` passes against real PostgreSQL with green `ruff` and `mypy` CI checks (`OKR-4`, `INV-13`).
- Route-enumeration and cross-user IDOR tests confirm zero unprotected non-public routes and zero PII leaks (`OKR-4`, `INV-14`).
- Real Didit sandbox KYC (`BVN`/`NIN` + liveness) transitions a test user to `approved` and `assert_can_disburse` gates unverified actions (`OKR-3`, `INV-8`).

## Boundaries

- Non-goal: TOTP MFA (`E1-S7`, P2) and international KYC adapter (`E2-S8`, P2) unless P0+P1 finish early.
- Non-goal: Ledger postings, virtual collection accounts, or split rules (owned by `E02` and `E03`).
- Touch point: `VerificationProvider` (Didit sandbox) — identity + liveness + signed webhooks; owner: `epic-identity-onboarding-kyc`.
- Touch point: `EmailProvider` (Resend free tier) — port foundation for verification/reset emails; extended by `epic-visibility-statements-notifications`.

## References

- parent — _bmad-output/initiative-paysplit/initiative-paysplit.md, section Capabilities
- prd — _bmad-output/initiative-paysplit/prd-paysplit/prd-paysplit.md, section Epic map (E01)
- companion — _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md, section Invariants and decisions (AD-1, AD-2, AD-6, AD-7)
- spec — docs/PaySplit Backend Master Build Specification for AI Agents.md, section 10 (E0, E1, E2, E12)

## Notes

- Decision: 2026-12-07 — Folded Master Spec `E0` (foundation), `E12` (security/audit/observability baseline), and `EmailProvider` port foundation into `E01` so `E01` is independently runnable and testable.
- Decision: 2026-12-07 — Skipped per-epic `arch-epic` for `E01` (faster 3-day hackathon path); story `1.1` detailed directly from `arch-spine-paysplit.md` and Master Spec Sections 7 & 9.
- Open question: Confirm tiered `transaction_limits` kobo caps before seeding (`OQ-4` in `initiative-paysplit.md`).
