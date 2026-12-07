---
id: 1
type: story
title: "Project baseline, rotating JWT auth, email verification & security tests"
parent: epic-identity-onboarding-kyc
covers:
  - E01-REQ-01
  - E01-REQ-02
  - E01-REQ-03
  - E01-REQ-09
  - E01-REQ-10
okrs:
  - OKR-3
  - OKR-4
  - OKR-5
invariants:
  - INV-13
  - INV-14
context:
  - _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md
  - docs/PaySplit Backend Master Build Specification for AI Agents.md
after: []
refined: true
hitl: true
risk: high
---

# Project baseline, rotating JWT auth, email verification & security tests

## Description

A customer registers, verifies email via Resend, logs in with rotating hashed refresh tokens, and resets passwords on a runnable FastAPI/Postgres skeleton with CI, audit logs, rate limits, and route-enumeration/IDOR security tests. A person provisions the Neon DB and Resend sandbox keys first.

## Requirements

- **E01-REQ-01 — Fail-fast config & migrations:** WHEN the API boots without required env vars, `config` shall abort startup immediately.
- **E01-REQ-01 — Health endpoints:** WHEN `/health/live` or `/health/ready` is called, the API shall report process and PostgreSQL readiness.
- **E01-REQ-01 — Customer registration:** WHEN a customer submits valid registration details, `auth` shall store an `argon2` password hash.
- **E01-REQ-01 — Duplicate email privacy:** IF a registration email already exists, THEN `auth` shall respond without revealing account existence.
- **E01-REQ-01 — Verification email dispatch:** WHEN a customer registers or requests resend, `auth` shall send a single-use hashed token via `EmailProvider`.
- **E01-REQ-02 — Email verification:** WHEN a valid verification token is submitted, `auth` shall mark `email_verified_at` and reject reuse.
- **E01-REQ-02 — Login & token rotation:** WHEN a verified user logs in or refreshes, `auth` shall issue a JWT and rotate the hashed refresh token.
- **E01-REQ-02 — Token reuse revocation:** IF a rotated refresh token is reused, THEN `auth` shall revoke the entire token family immediately.
- **E01-REQ-02 — Password reset:** WHEN a valid password-reset token is submitted, `auth` shall update the password and revoke all active sessions.
- **E01-REQ-02 — Auth audit trail:** WHEN login, logout, verification, or password reset occurs, `audit` shall append an immutable `audit_logs` row.
- **E01-REQ-03 — Route authorization:** WHEN any non-public endpoint is called, FastAPI shall enforce `current_user`, `require_verified_email`, or `require_admin`.
- **E01-REQ-03 — Auth rate limiting:** IF auth endpoint requests exceed configured limits, THEN the rate limiter shall return `429` with `Retry-After`.
- **E01-REQ-09 — Strict validation & headers:** PaySplit shall reject unknown request fields with `extra="forbid"`, enforce CORS allow-list, and isolate customer queries by `current_user.id`.
- **E01-REQ-10 (OKR-4) — Security & CI gates:** WHEN CI runs against PostgreSQL, `pytest`, `ruff`, and `mypy` shall prove zero unprotected routes and zero PII in logs.

## Invariants & Boundaries

- Binding invariants: `INV-13` (Real sandbox integrations), `INV-14` (Secrets and PII protection)
- Must not change: Pure `core/` package must remain free of FastAPI, SQLAlchemy, Pydantic, or provider SDK imports (`AD-1`).

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| E01-REQ-01 | Missing `JWT_SECRET` at boot | Startup raises validation error | Unit test |
| E01-REQ-01 | `POST /api/v1/auth/register` with matching password | `201` created; `argon2` hash stored; verification email queued via `EmailProvider` | Integration test |
| E01-REQ-02 | Reuse an already-rotated refresh token | `401` rejected; entire token family revoked in `refresh_tokens` | Integration test |
| E01-REQ-02 | `POST /api/v1/auth/reset-password` with valid token | Password updated; all user sessions revoked; `audit_logs` entry written | Integration test |
| E01-REQ-03 | Exceed `login` rate limit; call protected route without token | `429` with `Retry-After`; `401` on unauthenticated route | Integration test |
| E01-REQ-09 / 10 | Route-enumeration & cross-user IDOR test; `ruff` + `mypy` | Zero unprotected non-public routes; zero PII in logs; CI green | Automated CI suite |

Verify: Register a user, verify email via Resend sandbox, log in, rotate/reuse-revoke a refresh token, reset password, and confirm `ruff`, `mypy`, and real-Postgres `pytest` pass.

## References

- parent — _bmad-output/initiative-paysplit/tickets/epic-identity-onboarding-kyc/epic-identity-onboarding-kyc.md, section Requirements
- architecture — _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md, section Invariants and decisions (AD-1, AD-2, AD-6, AD-7)
- spec — docs/PaySplit Backend Master Build Specification for AI Agents.md, section 10 (E0, E1, E12)

## Notes

- HITL: A person must provision the Neon PostgreSQL connection string (`DATABASE_URL` + `-pooler`) and Resend sandbox API key in `.env` before live email/DB verification.
- High-risk check: Beyond functional tests, CI must run the route-enumeration authorization test and grep test logs/responses for plaintext secrets or tokens.
