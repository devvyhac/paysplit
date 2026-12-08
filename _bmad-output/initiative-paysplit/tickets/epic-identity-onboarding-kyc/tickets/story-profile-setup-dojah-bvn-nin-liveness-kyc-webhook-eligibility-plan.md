---
title: 'Profile setup, Didit BVN/NIN + liveness KYC, webhook & eligibility gating'
type: feature
ticket: '2'
created: '2026-12-08'
status: done
baseline_revision: '5d7c7d81f3c66b1aebbdad8b890116873355e626'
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

**Traces:** E01-REQ-04, E01-REQ-05, E01-REQ-06, E01-REQ-07, E01-REQ-08, E01-REQ-10, INV-8, INV-13, INV-14, OKR-3, OKR-4, OKR-5

**Problem:** Email-verified users cannot yet set their country/phone profile, complete Nigerian BVN/NIN + liveness KYC via Didit, or be gated by backend eligibility and tiered disbursement limits.

**Approach:** Add `users` profile/phone validation (`user_profiles`), a country-routed `VerificationProvider` port with a Didit sandbox adapter (`https://verification.didit.me`, `x-api-key` auth, `/v3/database-validation/` + `/v3/liveness/` or `/v3/session/`), Fernet/AES-GCM PII encryption with last-4 masking, raw-body HMAC (`X-Signature-V2` / `X-Signature` + `X-Timestamp`) KYC webhook processing (`provider_events` + `kyc_events`), `GET /kyc/status` resumption, and centralized `assert_can_disburse` gating backed by seeded `transaction_limits`.

## Boundaries & Constraints

**Always:**
- `INV-8`: `assert_can_disburse` must reject restricted financial actions (`rule_activation`, `split_execution`, `beneficiary_payout`, `wallet_to_salary`) with `403` whenever KYC `overall_status != "approved"`, user `status != "active"`, or `amount` exceeds seeded `transaction_limits`.
- `INV-13`: Integrate real Didit sandbox behind `VerificationProvider` while keeping `src/paysplit/core/` free of FastAPI, SQLAlchemy, Pydantic, or Didit SDK imports (`AD-1`).
- `INV-14`: Encrypt `BVN`/`NIN` at rest via `cryptography`, store only `identifier_last4` in clear, mask all API responses, verify raw-body HMAC signatures (`401` on failure), and omit plaintext PII from logs.
- `AD-2`: Never hold open DB transactions or row locks during Didit HTTP calls.

**Never:**
- Implement ledger postings, virtual collection accounts, wallets, beneficiaries, or split rules (owned by `E02` and `E03`).
- Implement international KYC adapters beyond documenting the extension point (`E2-S8`, P2).
- Commit `.env` or live sandbox secrets to version control.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| E01-REQ-04 | Profile & phone setup | Verified user submits `country="NG"` + valid Nigerian phone (`+234...` or `080...`) vs invalid phone | `200` normalized E.164 phone persisted in `user_profiles` | `422` `VALIDATION_ERROR` on invalid phone format; `403` if email unverified |
| E01-REQ-05 | Start KYC & region routing | Verified user with profile submits `id_type` (`bvn` or `nin`) + `identifier` | Country router selects Didit (`NG`); `identifier_encrypted` + `identifier_last4` stored; masked response | `422` on unsupported country or invalid ID format; `409` if already `approved` |
| E01-REQ-05 | Challenge code validation | Didit requires OTP/code; user submits valid vs wrong/expired code | Valid code advances identity check; wrong/expired leaves status unchanged | `400` `KYC_CHALLENGE_FAILED` on wrong/expired code |
| E01-REQ-05 | Liveness submission | Identity passed; user submits selfie/liveness payload | Starts Didit liveness (`/v3/liveness/` or `/v3/session/`); keeps `overall_status="pending_review"` or `"in_progress"` until provider confirms | `409` if identity has not passed |
| E01-REQ-06 | Signed vs invalid/duplicate webhook | `POST /api/v1/webhooks/kyc` with valid HMAC (`X-Signature-V2` / `X-Signature` + `X-Timestamp`, `approved`) vs bad HMAC vs duplicate `event_key` | Valid sets `kyc_events`, `overall_status="approved"`, enqueues notification job, writes audit log | `401` on invalid raw-body HMAC; duplicate returns `200` no-op |
| E01-REQ-07 | Eligibility & tier limit gate | Unverified user or verified user with `amount > 50_000_000` kobo calls `assert_can_disburse` | Verified within tier caps passes | `403` (`KYC_REQUIRED` or `TIER_LIMIT_EXCEEDED`) with `next_step` in `details` |
| E01-REQ-08 | Onboarding resumption | Client calls `GET /api/v1/kyc/status` at any step | Returns `overall_status`, `identity_status`, `liveness_status`, `identifier_last4`, `tier`, `next_action` | Returns `not_started` + `start_kyc` when no record exists |
| E01-REQ-10 | Security & PII scan | Security suite against PostgreSQL | Zero unprotected routes, `401`/`403` enforced, zero plaintext BVN/NIN in logs or responses | Test fails on any leak or unprotected route |

</frozen-after-approval>

## Code Map

- `pyproject.toml`, `.env.example` -- Add `cryptography` and `phonenumbers` dependencies; document `PII_ENCRYPTION_KEY`, `DIDIT_API_KEY`, `DIDIT_WEBHOOK_SECRET`, `DIDIT_BASE_URL`.
- `src/paysplit/common/config.py` -- Extend `Settings` with PII encryption key and Didit sandbox settings (fail-fast validation on `PII_ENCRYPTION_KEY`).
- `src/paysplit/common/security.py` -- Reuse `hash_token`; add `encrypt_pii(plaintext, key)` and `decrypt_pii(ciphertext, key)` using `cryptography.fernet.Fernet` + `mask_identifier(value)`.
- `src/paysplit/common/logging.py` -- Extend `scrub_string` / `scrub_value` so KYC payloads/identifiers never appear in structured JSON logs.
- `src/paysplit/core/kyc_types.py` -- Pure-Python normalized `KycStatus` enum/constants (`AD-1`: zero framework/SDK imports).
- `src/paysplit/adapters/verification/` -- `port.py` (`VerificationProvider` protocol, DTOs, `VerificationError`), `router.py` (country adapter router + documented international extension point), `didit.py` (`httpx` Didit sandbox adapter with `x-api-key` auth, `/v3/database-validation/` + `/v3/liveness/` or `/v3/session/`, and `X-Signature-V2` / `X-Signature` + `X-Timestamp` raw-body HMAC-SHA256 verification).
- `src/paysplit/modules/users/` -- `models.py` (`UserProfile`), `schemas.py` (country-validated phone with `BaseRequest`), `service.py`, `router.py` (`/api/v1/me*`).
- `src/paysplit/modules/kyc/` -- `models.py` (`KycVerification`, `KycEvent`, `TransactionLimit`), `schemas.py` (masked response DTOs), `service.py` (KYC flow, webhook state mapping, `assert_can_disburse`), `router.py` (`/api/v1/kyc/*`).
- `src/paysplit/modules/webhooks/` -- `models.py` (`ProviderEvent`), `router.py` (`POST /api/v1/webhooks/kyc` with `Depends(public_route)`).
- `src/paysplit/modules/auth/dependencies.py` -- Add `("POST", "/api/v1/webhooks/kyc")` to `PUBLIC_ROUTES`.
- `src/paysplit/worker.py`, `src/paysplit/main.py`, `alembic/env.py`, `alembic/versions/0002_profile_kyc_limits.py` -- Add `kyc_notification` job handler in `worker.py`, mount new routers in `main.py`, register models in `alembic/env.py`, and migrate + seed `transaction_limits`.
- `tests/conftest.py`, `tests/unit/`, `tests/integration/`, `tests/security/` -- Update `TRUNCATE` list; add `FakeVerificationAdapter`, unit, real-Postgres integration, and security tests.

## Tasks & Acceptance

**Execution:**
- [x] `pyproject.toml`, `.env.example`, `src/paysplit/common/config.py`, `src/paysplit/common/security.py`, `src/paysplit/common/logging.py` -- Add `cryptography` + `phonenumbers`, Didit/encryption settings, Fernet PII encryption/masking helpers, and BVN/NIN log scrubbing -- Establishes `INV-14` crypto and config baseline.
- [x] `src/paysplit/core/kyc_types.py`, `src/paysplit/adapters/verification/port.py`, `src/paysplit/adapters/verification/router.py`, `src/paysplit/adapters/verification/didit.py` -- Define pure normalized `KycStatus`, `VerificationProvider` protocol, country router, and Didit sandbox `httpx` + HMAC adapter -- Satisfies `AD-1`, `AD-2`, and `INV-13`.
- [x] `src/paysplit/modules/users/models.py`, `src/paysplit/modules/kyc/models.py`, `src/paysplit/modules/webhooks/models.py`, `alembic/env.py`, `alembic/versions/0002_profile_kyc_limits.py` -- Create `user_profiles`, `kyc_verifications`, `kyc_events`, `provider_events`, and `transaction_limits` tables and seed `unverified` (`0`) and `verified` (`50_000_000` / `200_000_000` / `1_000_000_000` kobo) tiers -- Persists profile, KYC, webhook dedupe, and limit tiers.
- [x] `src/paysplit/modules/users/schemas.py`, `src/paysplit/modules/users/service.py`, `src/paysplit/modules/users/router.py` -- Implement `GET /api/v1/me`, `PATCH /api/v1/me`, and `PUT /api/v1/me/profile` with `phonenumbers` country validation (`422` on invalid) -- Delivers `E01-REQ-04`.
- [x] `src/paysplit/modules/kyc/schemas.py`, `src/paysplit/modules/kyc/service.py`, `src/paysplit/modules/kyc/router.py`, `src/paysplit/worker.py` -- Implement `POST /api/v1/kyc/start`, `POST /api/v1/kyc/submit-code`, `POST /api/v1/kyc/liveness`, `GET /api/v1/kyc/status`, `assert_can_disburse`, and `kyc_notification` worker job -- Delivers `E01-REQ-05`, `E01-REQ-07`, `E01-REQ-08`.
- [x] `src/paysplit/modules/webhooks/router.py`, `src/paysplit/modules/auth/dependencies.py`, `src/paysplit/main.py` -- Implement `POST /api/v1/webhooks/kyc` (raw-body HMAC + `provider_events` idempotency + `audit.record`), update `PUBLIC_ROUTES`, and mount routers -- Delivers `E01-REQ-06`.
- [x] `tests/conftest.py`, `tests/unit/`, `tests/integration/`, `tests/security/` -- Add unit, real-Postgres integration, and security tests covering every I/O Matrix row, `assert_can_disburse` across all restricted action kinds, HMAC rejection, route enumeration, and zero-PII log/response checks -- Verifies `E01-REQ-10` and `OKR-4`.

**Acceptance Criteria:**
- E01-REQ-04: WHEN an email-verified user submits a valid country and phone to `PUT /api/v1/me/profile`, `users` shall persist normalized E.164 phone in `user_profiles`, and reject malformed phones with `422`.
- E01-REQ-05 (OKR-3): WHEN a verified user completes BVN/NIN + optional challenge code + liveness via `VerificationProvider`, `kyc` shall encrypt identifiers at rest, mask all API responses to `identifier_last4`, and never hold DB transactions open during Didit HTTP calls.
- E01-REQ-06: WHEN `POST /api/v1/webhooks/kyc` receives a signed event, `webhooks` shall verify raw-body HMAC (`401` on invalid), deduplicate via `provider_events`, set `overall_status="approved"` only when both identity and liveness pass, and enqueue a notification job.
- E01-REQ-07 / E01-REQ-08 (OKR-5): WHILE KYC is not `approved` or amount exceeds seeded `transaction_limits`, `assert_can_disburse` shall raise `403` with structured error code and next step; `GET /api/v1/kyc/status` shall return current step and `next_action`.
- E01-REQ-10 (OKR-4): WHEN `ruff`, `mypy src/paysplit/core`, and `pytest` run against PostgreSQL, all checks shall pass with zero unprotected non-public routes and zero plaintext BVN/NIN in logs or responses.

## Implementation Notes

## Plan Change Log

## Review Triage Log

### Pass 1 (lenses: `quick`)
Counts: high=2, medium=3, low=0, false=0, maybe-false=0

| Finding | Verdict | Route | Evidence |
| --- | --- | --- | --- |
| `src/paysplit/modules/kyc/router.py` (`start_kyc`, `submit_code`, `start_liveness`) holds `get_db` auth transaction open during Didit HTTP calls | `medium` | `patch` | Verified in `auth/dependencies.py` & `common/db.py`: `current_user` runs `session.get(User, user_id)` on `get_db`, leaving the transaction `idle in transaction` across provider HTTP I/O (`AD-2`). |
| `src/paysplit/modules/kyc/service.py` (`apply_webhook_event`, `start_liveness`) allows backward state regression from `approved` | `high` | `patch` | Verified in `kyc/service.py`: `apply_webhook_event` overwrites `overall_status` from `approved` to `pending_review`/`action_required` while leaving `tier="verified"`, and `start_liveness` lacks `with_for_update()` and an `approved` guard (`INV-7`). |
| `src/paysplit/adapters/verification/didit.py` (`parse_webhook`) & `kyc/service.py` (`apply_webhook_event`) promote `identity_status` to `passed` on generic `approved` webhook | `high` | `patch` | Verified in `didit.py` & `kyc/service.py`: an `approved` webhook unconditionally sets `identity_status="passed"` even if `ver.identity_status != "passed"`, bypassing `E01-REQ-06`. |
| `src/paysplit/modules/kyc/service.py` (`assert_can_disburse`) ignores `daily_cap_kobo` and `monthly_cap_kobo` | `medium` | `patch` | Verified in `kyc/service.py` & `0002_profile_kyc_limits.py`: `transaction_limits` seeds daily/monthly caps, but `assert_can_disburse` only checks `per_transfer_cap_kobo`. |
| `src/paysplit/adapters/verification/didit.py` (`start_kyc`) treats HTTP 200 with `valid=False` or `status=failed/rejected` as `passed` | `medium` | `patch` | Verified in `didit.py`: `start_kyc` only checks `otp_required`/`requires_code` on HTTP 200 and otherwise sets `identity_status="passed"`. |

## Design Notes

- **Lock-free Didit HTTP calls (`AD-2`):** `start_kyc`, `submit_code`, and `start_liveness` validate state in a short DB read/commit, release the DB session before calling `VerificationProvider` over `httpx`, and open a new transaction to persist the encrypted identifier, `kyc_events`, and `audit_logs`.
- **PII encryption & logging (`INV-14`):** `PII_ENCRYPTION_KEY` is a Fernet key validated at startup; `kyc_verifications` stores `identifier_encrypted` (Fernet ciphertext) and `identifier_last4` (4 chars). `DiditVerificationAdapter` and `kyc/service.py` never log raw identifiers or raw webhook payloads.
- **Eligibility gate (`INV-8`):** `assert_can_disburse(session, user, amount_kobo, kind)` is a reusable service function in `paysplit.modules.kyc.service` (accepting `kind` in `{"rule_activation", "split_execution", "beneficiary_payout", "wallet_to_salary"}`) that checks `user.status == "active"`, `kyc.overall_status == "approved"`, and `transaction_limits` for the user's tier (`unverified` vs `verified`).

## Verification

**Commands:**
- `uv run ruff check .` -- expected: exit 0, zero lint errors.
- `uv run mypy src/paysplit/core` -- expected: exit 0, strict type check clean.
- `uv run pytest tests/unit` -- expected: all unit tests pass without external DB.
- `uv run pytest tests/integration tests/security` -- expected: all real-Postgres profile, KYC, webhook, eligibility gate, route-enumeration, and PII-log tests pass.

**Manual checks (if no CLI):**
- Provision `PII_ENCRYPTION_KEY`, `DIDIT_API_KEY`, `DIDIT_WEBHOOK_SECRET`, and `DIDIT_BASE_URL` in `.env`, run `uv run alembic upgrade head`, and smoke-test `PUT /api/v1/me/profile` -> `POST /api/v1/kyc/start` -> `POST /api/v1/kyc/liveness` -> signed webhook -> `GET /api/v1/kyc/status` against Didit sandbox (`OKR-3`).

## Code Review

### 2026-12-08

> **Code review complete.** 0 `decision-needed`, 16 `patch`, 0 `defer`, 2 rejected.

- [x] [Review][Patch] `apply_webhook_event` inverted `identity_status` condition blocks `"passed"` transitions [src/paysplit/modules/kyc/service.py:414-418]
- [x] [Review][Patch] Approved webhook omitting `identity_status` when `ver.identity_status == "pending"` leaves verification `in_progress` instead of `approved` [src/paysplit/modules/kyc/service.py:421-425]
- [x] [Review][Patch] `mask_identifier(..., visible_digits <= 0)` returns unmasked PII via `value[-0:]` [src/paysplit/common/security.py:117-123]
- [x] [Review][Patch] `derive_next_action` returns `"submit_liveness"` instead of `"await_verification"` when `identity_status == "pending"` [src/paysplit/core/kyc_types.py:62-83]
- [x] [Review][Patch] `submit_code` uses stale `liveness_status` and lacks terminal-state guard in Session 2 [src/paysplit/modules/kyc/service.py:222-277]
- [x] [Review][Patch] `start_kyc` allows concurrent in-flight verifications and unhandled `IntegrityError` on `provider_reference` [src/paysplit/modules/kyc/service.py:110-157]
- [x] [Review][Patch] `assert_can_disburse` accepts `amount_kobo <= 0` and negative spent totals [src/paysplit/modules/kyc/service.py:518-555]
- [x] [Review][Patch] `DiditVerificationAdapter._request` lets `JSONDecodeError` escape as HTTP 500 [src/paysplit/adapters/verification/didit.py:143-144]
- [x] [Review][Patch] `_process_kyc_notification_job` lacks `ValueError` guard on `user_id` UUID and HTML escaping [src/paysplit/worker.py:272]
- [x] [Review][Patch] `UpdateMeRequest` accepts whitespace-only names; `upsert_profile` cannot clear `expected_salary_day` and lacks `IntegrityError` handling [src/paysplit/modules/users/service.py:80-93]
- [x] [Review][Patch] `kyc_notification` worker job (`run_once`) execution is untested [tests/integration/test_profile_kyc_flows.py:276-279]
- [x] [Review][Patch] `POST /api/v1/kyc/start` `PROFILE_REQUIRED` and `UNSUPPORTED_COUNTRY` paths are untested [tests/integration/test_profile_kyc_flows.py:153-165]
- [x] [Review][Patch] `DiditVerificationAdapter` error/timeout mapping and `rejected`/`reverification_required` webhook transitions are untested [tests/unit/test_kyc_core_and_adapters.py:121-269]
- [x] [Review][Patch] `test_kyc_pii_security.py` has dead handler code and vacuous log assertion (`assert len(records_rendered) > 0` missing) [tests/security/test_kyc_pii_security.py:735-801]
- [x] [Review][Patch] `FakeVerificationAdapter.parse_webhook` stringifies `None` and omits `reverification_required`/`failed` mapping [tests/fakes.py:238-270]
- [x] [Review][Patch] `TransactionLimit` seeding in `conftest.py` only checks `limit(1)` instead of checking each required tier [tests/conftest.py:72-93]

**Rejected:**
- `src/paysplit/modules/kyc/router.py` (`db.expunge(user); db.rollback()`): `false` — `db.rollback()` ends the DB transaction immediately; `AD-2` forbids open DB transactions or row locks during HTTP calls, not `Depends(get_db)` pool lifecycle.
- Missing tests in Group 1 / production code in Group 2: `false` — artifact of chunking the review into Group 1 (`src/`) and Group 2 (`tests/`).
