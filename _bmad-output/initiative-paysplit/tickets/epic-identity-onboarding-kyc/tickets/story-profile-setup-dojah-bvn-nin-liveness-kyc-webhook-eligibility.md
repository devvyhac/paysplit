---
id: 2
type: story
title: "Profile setup, Didit BVN/NIN + liveness KYC, webhook & eligibility gating"
parent: epic-identity-onboarding-kyc
covers:
  - E01-REQ-04
  - E01-REQ-05
  - E01-REQ-06
  - E01-REQ-07
  - E01-REQ-08
  - E01-REQ-10
okrs:
  - OKR-3
  - OKR-4
  - OKR-5
invariants:
  - INV-8
  - INV-13
  - INV-14
context:
  - _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md
  - docs/PaySplit Backend Master Build Specification for AI Agents.md
after: [1]
refined: true
hitl: true
risk: high
---

# Profile setup, Didit BVN/NIN + liveness KYC, webhook & eligibility gating

## Description

An email-verified customer sets country/phone and completes Didit BVN or NIN plus liveness verification, unlocking financial actions via `assert_can_disburse` while unverified callers receive `403` and PII stays encrypted and masked. A person provides Didit sandbox credentials (`DIDIT_API_KEY`, `DIDIT_WEBHOOK_SECRET`, `DIDIT_BASE_URL`) and encryption key in `.env`.

## Requirements

- **E01-REQ-04 — Profile & phone setup:** WHEN an email-verified user submits a valid country and phone, `users` shall persist `user_profiles`.
- **E01-REQ-04 — Invalid phone rejection:** IF a submitted phone fails the country format check, THEN `users` shall reject the request with `422`.
- **E01-REQ-05 (OKR-3) — KYC region routing:** WHEN a verified user starts KYC, `kyc` shall select the country adapter via `VerificationProvider`.
- **E01-REQ-05 (OKR-3) — Encrypted identifier storage:** WHEN a user submits BVN or NIN, `kyc` shall store an encrypted identifier with only `identifier_last4` in clear.
- **E01-REQ-05 — Masked KYC responses:** WHEN an API response returns KYC details, `kyc` shall mask BVN and NIN to the last four digits.
- **E01-REQ-05 — Challenge code validation:** IF Didit requires a verification code, THEN `kyc` shall reject wrong or expired codes without advancing status.
- **E01-REQ-05 (OKR-3) — Liveness submission:** WHEN identity passes, `kyc` shall start Didit liveness (`/v3/liveness/` or `/v3/session/`) and keep status `pending` until provider confirmation arrives.
- **E01-REQ-06 — Webhook signature verification:** IF a KYC webhook fails raw-body HMAC signature verification (`X-Signature-V2` / `X-Signature` + `X-Timestamp`), THEN `webhooks` shall reject the payload with `401`.
- **E01-REQ-06 — Webhook idempotency:** IF Didit delivers a duplicate KYC webhook event, THEN `kyc` shall ignore the duplicate without mutating state.
- **E01-REQ-06 — Approval & event logging:** WHEN both identity and liveness pass, `kyc` shall record `kyc_events` and set `overall_status` to `approved`.
- **E01-REQ-06 — Verification notification:** WHEN KYC reaches a terminal result, `kyc` shall enqueue a verification-result notification job.
- **E01-REQ-07 — Unverified action gate:** WHILE a user's KYC status is not `approved`, `assert_can_disburse` shall reject restricted financial actions with `403`.
- **E01-REQ-07 — Tiered limit enforcement:** IF a disbursement exceeds seeded `transaction_limits` caps, THEN `assert_can_disburse` shall reject the request with `403`.
- **E01-REQ-08 (OKR-5) — Onboarding resumption:** WHEN a client calls `GET /kyc/status`, `kyc` shall return the current KYC step and next action.
- **E01-REQ-10 (OKR-4) — PII & gate security tests:** WHEN security tests run against PostgreSQL, `pytest` shall verify `403` gating, masked responses, and zero PII in logs.

## Invariants & Boundaries

- Binding invariants: `INV-8` (Backend KYC gating), `INV-13` (Real sandbox integrations), `INV-14` (Secrets and PII protection)
- Must not change: Pure `core/` package must remain free of FastAPI, SQLAlchemy, Pydantic, or Didit SDK imports (`AD-1`); services must never hold open DB transactions during Didit HTTP calls (`AD-2`).

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| E01-REQ-04 | Valid `NG` country + Nigerian phone vs malformed phone | `200` profile persisted; `422` on invalid format | Integration test |
| E01-REQ-05 | Submit `BVN` or `NIN` + liveness via `VerificationProvider` | Ciphertext stored in DB; API returns `identifier_last4` only | Integration test |
| E01-REQ-06 | Signed Didit webhook (`approved`, `X-Signature-V2` / `X-Signature` + `X-Timestamp`) vs invalid HMAC / duplicate | `approved` after identity + liveness; `401` on bad sig; duplicate is no-op | Integration test |
| E01-REQ-07 | Unverified user or over-cap amount calls restricted action | `403` with structured error code and next step | Integration test |
| E01-REQ-08 | `GET /kyc/status` after partial onboarding | Returns current step and next action for resumption | Integration test |
| E01-REQ-10 | Security suite against PostgreSQL | Zero plaintext BVN/NIN in logs/responses; `assert_can_disburse` enforced | Security test |

Verify: Submit Nigeria profile and Didit KYC, process signed webhook to `approved`, confirm `GET /kyc/status` resumption, and verify `403` gating and zero PII leaks in logs/responses.

## References

- parent — _bmad-output/initiative-paysplit/tickets/epic-identity-onboarding-kyc/epic-identity-onboarding-kyc.md, section Requirements
- architecture — _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md, section Invariants and decisions (AD-1, AD-2, AD-6)
- spec — docs/PaySplit Backend Master Build Specification for AI Agents.md, section 10 (E2. Profile, KYC and eligibility gating)

## Notes

- HITL: A person must provision Didit sandbox credentials (`DIDIT_API_KEY`, `DIDIT_WEBHOOK_SECRET`, `DIDIT_BASE_URL`) and the PII encryption key in `.env` before live Didit sandbox verification.
- High-risk check: Beyond functional tests, CI must verify raw-body HMAC webhook rejection (`401`), `403` gating on every restricted endpoint, and grep test logs/responses for plaintext `BVN` or `NIN`.
- Decision: 2026-12-08 — Seed `transaction_limits` with `unverified` (0 kobo disbursement) and `verified` (500,000 NGN per-transfer / 2,000,000 NGN daily / 10,000,000 NGN monthly in kobo) (`OQ-4` in `epic-identity-onboarding-kyc.md`).
