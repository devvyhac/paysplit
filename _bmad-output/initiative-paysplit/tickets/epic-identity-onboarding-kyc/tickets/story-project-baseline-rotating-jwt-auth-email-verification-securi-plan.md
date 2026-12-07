---
title: 'Project baseline, rotating JWT auth, email verification & security tests'
type: feature
ticket: '1'
created: '2026-12-07'
status: built
baseline_revision: '1c276f7404356779e7120f9185ae6f7065fb7ef4'
route: full
route_source: auto
risk: high
review: quick
review_source: pinned
lenses_ran:
  - quick
review_loop_iteration: 0
context:
  - _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md
  - docs/PaySplit Backend Master Build Specification for AI Agents.md
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Traces:** E01-REQ-01, E01-REQ-02, E01-REQ-03, E01-REQ-09, E01-REQ-10, INV-13, INV-14, OKR-3, OKR-4, OKR-5

**Problem:** PaySplit has no runnable application skeleton, database schema, authentication, or security test suite yet, blocking all downstream identity, ledger, and disbursement features.

**Approach:** Stand up the FastAPI + sync SQLAlchemy 2.0 + Alembic + `uv` project baseline with fail-fast config, health checks, CI, `EmailProvider` port (Resend adapter) via a transactional `jobs` outbox, rotating hashed JWT/refresh auth with family revocation, append-only `audit_logs`, rate limiting, and route-enumeration/IDOR security tests.

## Boundaries & Constraints

**Always:**
- `INV-13`: Integrate real `EmailProvider` (Resend) behind a vendor-agnostic port while keeping `src/paysplit/core/` free of FastAPI, SQLAlchemy, Pydantic, or provider SDK imports (`AD-1`).
- `INV-14`: Hash passwords with `argon2`, store only SHA-256 hashes of refresh and one-time tokens, omit secrets/tokens/PII from structured JSON logs, enforce Pydantic `extra="forbid"`, and protect every non-public route with `current_user`, `require_verified_email`, or `require_admin`.
- `AD-2`: Use sync SQLAlchemy 2.0 (`psycopg` 3) and never hold open DB transactions while calling `EmailProvider` over HTTP.

**Never:**
- Implement profile setup, Dojah BVN/NIN + liveness KYC, KYC webhooks, or `assert_can_disburse` gating (owned by Story `1.2`).
- Implement ledger postings, virtual collection accounts, wallets, beneficiaries, or split rules (owned by `E02` and `E03`).
- Implement TOTP MFA (deferred P2).
- Commit secrets or `.env` files to version control.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| E01-REQ-01 | Missing required env var at boot | `JWT_SECRET` unset | Startup aborts immediately | ValidationError raised before serving |
| E01-REQ-01 | Health readiness check | `GET /health/ready` | `200` when Postgres responds | `503` with standard error envelope if DB down |
| E01-REQ-01 | Register new or duplicate email | Valid payload (new or existing email) | `201`/`202` generic response; new user gets `argon2` hash + queued verify email | `422` on weak/mismatched password or unknown fields |
| E01-REQ-02 | Verify email with single-use token | Valid, expired, or reused token | Valid sets `email_verified_at` and marks `used_at` | `400` generic invalid/expired token error |
| E01-REQ-02 | Login & refresh rotation | Verified user credentials; valid refresh token | Access JWT + rotated hashed refresh token; old token revoked | `401` on bad credentials or unverified email |
| E01-REQ-02 | Rotated refresh token reuse | Already-rotated refresh token presented | `401` rejected; entire `family_id` revoked in `refresh_tokens` | Audit log recorded; all family sessions invalidated |
| E01-REQ-02 | Password reset | Valid reset token + new matching password | Password updated (`argon2`), all user sessions revoked, audit written | `400` on invalid/expired/reused token |
| E01-REQ-03 | Rate limit & route auth | Burst on `/auth/login`; unauthenticated protected call | `429` with `Retry-After`; `401` on protected route | `403` when non-admin calls `/admin/*` |
| E01-REQ-09 | Strict schema & headers | Extra field in JSON body; disallowed CORS origin | `422` rejected (`extra="forbid"`); security headers present | Standard error envelope with `request_id` |
| E01-REQ-10 | Route-enumeration & PII scan | Inspect all FastAPI routes & test logs/responses | Zero unprotected non-public routes; zero plaintext tokens/secrets in logs | Test suite fails immediately on leak |

</frozen-after-approval>

## Code Map

- `pyproject.toml`, `.env.example`, `docker-compose.yml`, `.github/workflows/ci.yml` -- `uv` dependencies, env template, local Postgres, CI (`ruff`, `mypy`, `pytest`).
- `alembic.ini`, `alembic/env.py`, `alembic/versions/` -- Alembic config using `DIRECT_DATABASE_URL` (`AD-8`) and initial schema migration.
- `src/paysplit/core/__init__.py` -- Pure-Python domain core package boundary (`AD-1`, zero framework/SDK imports).
- `src/paysplit/common/` -- `config.py` (fail-fast `BaseSettings`), `db.py` (sync engine/session), `errors.py` (error envelope), `logging.py` (JSON + PII scrubbing), `security.py` (`argon2`, SHA-256 token hashing, PyJWT), `rate_limit.py`, `middleware.py` (`request_id`, security headers), `schemas.py` (`BaseRequest` with `extra="forbid"`).
- `src/paysplit/adapters/email/` -- `port.py` (`EmailProvider` protocol) and `resend.py` (Resend sandbox adapter).
- `src/paysplit/modules/audit/` -- `models.py`, `service.py` (append-only `audit_logs` writer).
- `src/paysplit/modules/auth/` -- `models.py` (`User`, `RefreshToken`, `OneTimeToken`), `schemas.py`, `service.py`, `dependencies.py` (`current_user`, `require_verified_email`, `require_admin`), `router.py` (`/api/v1/auth/*`).
- `src/paysplit/worker.py` -- `jobs` table model, transactional enqueue helper, and `FOR UPDATE SKIP LOCKED` email dispatch runner.
- `src/paysplit/main.py` -- FastAPI app factory, CORS, exception handlers, `/health/live`, `/health/ready`, and `/api/v1` router mount.
- `tests/` -- `unit/`, `integration/`, `security/` suites covering config, auth flows, token reuse, rate limits, route enumeration, IDOR/RBAC, and log PII checks.

## Tasks & Acceptance

**Execution:**
- [x] `pyproject.toml`, `.env.example`, `docker-compose.yml`, `.github/workflows/ci.yml` -- Create `uv` project config (Python 3.12+, FastAPI, SQLAlchemy 2.0, psycopg3, Alembic, argon2-cffi, PyJWT, httpx, resend, pytest, ruff, mypy), env template, local Postgres compose, and CI workflow -- Establishes reproducible runnable baseline and CI gates.
- [x] `src/paysplit/core/__init__.py`, `src/paysplit/adapters/email/port.py`, `src/paysplit/adapters/email/resend.py` -- Create pure `core/` boundary and `EmailProvider` protocol + Resend adapter -- Satisfies `AD-1` and `INV-13`.
- [x] `src/paysplit/common/` (`config.py`, `db.py`, `errors.py`, `logging.py`, `security.py`, `rate_limit.py`, `middleware.py`, `schemas.py`) -- Implement fail-fast settings, sync DB session/engine, standard error envelope, PII-scrubbed JSON logging, argon2/JWT/hash helpers, in-memory sliding-window rate limiter, security headers, and `extra="forbid"` base schema -- Provides shared security and operational backbone.
- [x] `alembic.ini`, `alembic/env.py`, `src/paysplit/modules/auth/models.py`, `src/paysplit/modules/audit/models.py`, `src/paysplit/worker.py`, `alembic/versions/0001_auth_audit_jobs.py` -- Define `users`, `refresh_tokens` (with `family_id`), `one_time_tokens`, `audit_logs`, `jobs`, and `email_logs` tables plus initial migration -- Persists auth, audit, and email outbox state.
- [x] `src/paysplit/modules/audit/service.py`, `src/paysplit/worker.py` -- Implement `audit.record()` and transactional `jobs` enqueue + `FOR UPDATE SKIP LOCKED` email worker loop -- Enables immutable audit trail and non-blocking email dispatch (`AD-2`, `AD-4`).
- [x] `src/paysplit/modules/auth/` (`schemas.py`, `service.py`, `dependencies.py`, `router.py`), `src/paysplit/main.py` -- Implement all 8 `/api/v1/auth/*` endpoints, `current_user`/`require_verified_email`/`require_admin` dependencies, public-route marker, and FastAPI app with `/health/live` & `/health/ready` -- Delivers complete Story 1.1 auth & baseline API.
- [x] `tests/unit/`, `tests/integration/`, `tests/security/` -- Add unit, real-Postgres integration, and security tests for every I/O Matrix row (including route-enumeration, admin RBAC, refresh reuse family revocation, rate limiting, and log PII scrubbing) -- Verifies `OKR-4` and `E01-REQ-10`.

**Acceptance Criteria:**
- E01-REQ-01: WHEN required env vars are missing at startup, `config` shall abort boot immediately; WHEN `/health/live` or `/health/ready` is called, the API shall report process and PostgreSQL readiness.
- E01-REQ-01: WHEN a customer registers, `auth` shall store an `argon2` password hash, avoid revealing duplicate emails, and queue a single-use hashed verification token via `EmailProvider`.
- E01-REQ-02: WHEN a user verifies email, logs in, refreshes, logs out, or resets password, `auth` shall rotate hashed refresh tokens, revoke the entire `family_id` on rotated-token reuse, revoke all sessions on password reset, and append an immutable `audit_logs` row.
- E01-REQ-03: WHEN any non-public route is called, FastAPI shall enforce `current_user`, `require_verified_email`, or `require_admin`; WHEN auth rate limits are exceeded, the limiter shall return `429` with `Retry-After`.
- E01-REQ-09 / E01-REQ-10 (OKR-4): WHEN `ruff`, `mypy src/paysplit/core`, and `pytest` run against PostgreSQL, all checks shall pass with zero unprotected non-public routes and zero PII/secrets in logs.

## Implementation Notes

- Implemented Story 1.1 baseline, auth flows, audit logs, transactional email outbox worker, and unit/security/integration test suites.

## Plan Change Log

## Review Triage Log

### Pass 1 (lenses: `quick`)
Counts: high=1, medium=5, low=0, false=0, maybe-false=0

| Finding | Verdict | Route | Evidence |
| --- | --- | --- | --- |
| `src/paysplit/modules/auth/models.py` `ix_users_email_lower` uses `func.lower("email")` string literal | `high` | `patch` | Verified in `models.py`: `func.lower("email")` compiles to constant `lower('email')`, breaking second-user inserts under `Base.metadata.create_all()`. |
| `src/paysplit/modules/auth/service.py` `register_user` lacks `IntegrityError` catch | `medium` | `patch` | Verified in `service.py`: concurrent registrations for same email can pass `SELECT` and raise unhandled `IntegrityError` (500), leaking email existence. |
| `src/paysplit/common/rate_limit.py` & `router.py` unconditionally trust `X-Forwarded-For` and never prune buckets | `medium` | `patch` | Verified in `rate_limit.py` & `router.py`: leftmost `X-Forwarded-For` allows rate-limit/audit-IP spoofing, and `_buckets` never deletes empty keys. |
| `src/paysplit/modules/auth/service.py` `verify_email` omits `user.status != "active"` check | `medium` | `patch` | Verified in `service.py`: unlike `login_user`/`refresh_tokens`/`reset_password`, `verify_email` only checks `user is None`. |
| `src/paysplit/worker.py` `_process_email_job` lacks catch-all `Exception` handler and `scrub_string` on errors | `medium` | `patch` | Verified in `worker.py`: non-`EmailDeliveryError` exceptions leave jobs stuck in `processing`, and `str(exc)` is stored unscrubbed. |
| `src/paysplit/common/logging.py` `scrub_string` omits email/`?token=` scrubbing & auth log scan test | `medium` | `patch` | Verified in `logging.py` & `test_logging_pii.py`: `scrub_string` only scrubs Bearer/JWT/Resend keys, not emails or `?token=` query params. |

## Design Notes

- **Refresh token family revocation:** `refresh_tokens` includes `family_id` (UUID) alongside `replaced_by`. On `/auth/refresh`, if a matching `token_hash` is already `revoked_at IS NOT NULL` or `replaced_by IS NOT NULL`, the service immediately revokes all active rows sharing that `family_id` in one `UPDATE`, commits, writes an `audit_logs` entry, and returns `401`.
- **Dual DB URLs (`AD-8`):** `Settings` accepts `DATABASE_URL` (Neon `-pooler` at runtime) and optional `DIRECT_DATABASE_URL` (used by `alembic/env.py`, falling back to `DATABASE_URL` locally).
- **Route-enumeration marker:** Public endpoints (`/health/live`, `/health/ready`, `/openapi.json`, `/docs`, `/redoc`, and public `/api/v1/auth/*` routes) are registered in an explicit `PUBLIC_ROUTES` set/dependency marker; the route-enumeration test inspects `app.routes` and fails if any non-public route lacks `current_user`, `require_verified_email`, or `require_admin`.

## Verification

**Commands:**
- `uv run ruff check .` -- expected: exit 0, zero lint errors.
- `uv run mypy src/paysplit/core` -- expected: exit 0, strict type check clean.
- `uv run pytest tests/unit` -- expected: all unit tests pass without external DB.
- `uv run pytest tests/integration tests/security` -- expected: all real-Postgres auth, rate-limit, route-enumeration, RBAC, and PII-log tests pass.

**Manual checks (if no CLI):**
- Provision Neon `DATABASE_URL` (`-pooler`), `DIRECT_DATABASE_URL`, and `RESEND_API_KEY` in `.env`, run `uv run alembic upgrade head`, and smoke-test `/auth/register` -> Resend sandbox email -> `/auth/verify-email` -> `/auth/login` -> `/auth/refresh` -> `/auth/reset-password` (`OKR-3`).
