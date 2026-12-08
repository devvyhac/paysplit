---
title: 'Paystack virtual collection account, pay-in webhook & sandbox simulation'
type: feature
ticket: '2'
created: '2026-12-08'
status: built
baseline_revision: '5625b4e12f71a796fa9f9251efff44f523d10ac8'
route: full
route_source: auto
risk: high
review: quick
review_source: pinned
lenses_ran: [quick]
review_loop_iteration: 0
context:
  - _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md
  - _bmad-output/initiative-paysplit/tickets/epic-salary-collection-ledger/arch-epic-salary-collection-ledger/arch-epic-salary-collection-ledger.md
  - _bmad-output/initiative-paysplit/tickets/epic-salary-collection-ledger/arch-epic-salary-collection-ledger/contract.yaml
  - docs/PaySplit Backend Master Build Specification for AI Agents.md
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Traces:** E02-REQ-05, E02-REQ-06, E02-REQ-07, E02-REQ-08, INV-1, INV-5, INV-13, OKR-1, OKR-2, OKR-3, OKR-4

**Problem:** Verified PaySplit users cannot provision a Paystack virtual **Salary Collection Account**, and the API cannot ingest signed Paystack pay-in webhooks or simulate sandbox pay-ins to credit the `salary` ledger and enqueue split jobs.

**Approach:** Implement the vendor-agnostic `PaymentProvider` port with a Paystack adapter (`create_virtual_account`, HMAC-SHA512 verification, `parse_pay_in_webhook`, `simulate_pay_in`), two-phase `collection_accounts` provisioning gated by `assert_kyc_approved`, and atomic `salary_payments` + `ledger` credit + `execute_split` outbox enqueueing in `POST /api/v1/webhooks/payments`.

## Boundaries & Constraints

**Always:**
- `INV-1`: Store and calculate all pay-in amounts as integer `kobo` (`BigInteger` > 0) with explicit `currency` (`NGN`), never `float`.
- `INV-5`: Enforce unique `provider_events(provider, event_key)`, `salary_payments(provider_reference)`, and `jobs(idempotency_key)` at PostgreSQL level.
- `INV-13`: Keep `src/paysplit/core/` free of FastAPI, SQLAlchemy, Pydantic, and Paystack SDK imports (`AD-1`), and isolate Paystack HTTP behind `PaymentProvider`.
- `AD-2` / `AD-9`: Commit `collection_accounts` (`status="pending"`) and its `salary` `LedgerAccount` before calling Paystack HTTP; update to `active` or `failed` in a second transaction.
- `AD-10`: Return full virtual `account_number` in `GET`/`POST /salary-account` for employer transfers, and filter `worker.py` `_claim_next_job` to registered job types so `execute_split` remains `pending` until `E04`.

**Never:**
- Hold PostgreSQL row locks or open DB transactions during Paystack HTTP calls (`AD-2`).
- Implement `wallets` CRUD (`3.1`), `execute_split` worker handler (`4.1`), or admin test-payin endpoints (`6.x`).
- Modify `assert_can_disburse`, `ledger_rules.py`, `ledger/service.py`, or `ProviderEvent` table constraints.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| E02-REQ-05 | First & repeat `POST /api/v1/salary-account` | KYC-approved user calls twice | 1st `201` (`active`, `salary` ledger account); 2nd `200` returning same account, 0 duplicates | No error expected |
| E02-REQ-05 | Unverified KYC provisioning | User with `KycStatus != APPROVED` calls `POST /api/v1/salary-account` | Rejected before provisioning or Paystack call | `403 KYC_REQUIRED` with `next_step` |
| E02-REQ-05 | Paystack DVA failure & retry | Paystack HTTP fails on 1st call, succeeds on 2nd | 1st saves `status="failed"` + `last_error`; 2nd resets `pending` -> `active` | 1st returns `502 PAYMENT_PROVIDER_ERROR` |
| E02-REQ-05 | Fetch collection account | `GET /api/v1/salary-account` (active vs missing) | `200` with NUBAN, bank, status, `ledger_account_id`; or missing | `404 COLLECTION_ACCOUNT_NOT_FOUND` |
| E02-REQ-06 | Invalid webhook signature | `POST /api/v1/webhooks/payments` with bad/missing `X-Paystack-Signature` | Rejected before JSON parsing; no `ProviderEvent` written | `401 INVALID_WEBHOOK_SIGNATURE` |
| E02-REQ-06 | Duplicate webhook event | Same `(provider, event_key)` delivered twice | 1st processes; 2nd returns `200 {status: "ok", duplicate: true}` with 0 balance change | No error expected |
| E02-REQ-07 | Confirmed pay-in (known account) | Signed `charge.success` matching active `account_number` | 1 `salary_payments` (`credited`), `+A` kobo `salary` ledger credit, 1 `execute_split` job | No error expected |
| E02-REQ-07 | Confirmed pay-in (unknown account) | Signed `charge.success` for unknown `account_number` | 1 `salary_payments` (`unmatched`, `user_id=NULL`) + `AuditLog`, `200 {outcome: "unmatched"}` | No error expected |
| E02-REQ-08 | `simulate_pay_in()` & 5x concurrent replay | 5 threads send identical signed pay-in to PostgreSQL | 1 `salary_payments`, 1 `ledger_transactions`, 1 `jobs` row, `verify_account()` drift = 0 | Duplicate threads return `200` |

</frozen-after-approval>

## Code Map

- `src/paysplit/common/config.py` -- Add Paystack settings (`PAYSTACK_SECRET_KEY`, `PAYSTACK_WEBHOOK_SECRET`, `PAYSTACK_BASE_URL`, `PAYSTACK_TIMEOUT_SECONDS`, `PAYSTACK_DVA_PREFERRED_BANK`) with safe defaults (do not add to `_reject_blank`).
- `src/paysplit/modules/kyc/service.py` -- Reuse `_latest_verification` & `derive_next_action` to add `assert_kyc_approved(session, user, *, action)`; leave `assert_can_disburse` unchanged.
- `src/paysplit/modules/auth/dependencies.py` -- Reuse `current_user`, `require_verified_email`, `public_route`; register `("POST", "/api/v1/webhooks/payments")` in `PUBLIC_ROUTES`.
- `src/paysplit/adapters/verification/port.py` & `didit.py` -- Reference `Protocol`, frozen dataclasses, `httpx.Client` injection, and error mapping for new `src/paysplit/adapters/payment/`.
- `src/paysplit/modules/ledger/service.py` & `src/paysplit/core/ledger_rules.py` -- Reuse `get_or_create_system_account`, `create_user_ledger_account`, `plan_salary_pay_in`, `post_plan`, `verify_account` (do not modify).
- `src/paysplit/modules/webhooks/router.py` & `models.py` -- Reuse `ProviderEvent`, `scrub_value`, raw-body HMAC verification, and savepoint dedupe pattern for `POST /webhooks/payments`.
- `src/paysplit/worker.py` -- Reuse `enqueue_job`; filter `_claim_next_job` to `REGISTERED_JOB_TYPES`.
- `alembic/versions/0003_ledger_core.py`, `alembic/env.py`, & `src/paysplit/main.py` -- Current head `0003_ledger_core`; wire `payment_provider` on `app.state` and mount `collection_accounts_router`.
- `tests/conftest.py` & `tests/fakes.py` -- Import new models in `conftest.py`, add `collection_accounts` and `salary_payments` to `TRUNCATE TABLE`, add `FakePaymentProvider`.

## Tasks & Acceptance

**Execution:**
- [x] `src/paysplit/common/config.py` & `src/paysplit/modules/kyc/service.py` -- Add optional Paystack `Settings` fields and `assert_kyc_approved(session, user, *, action)` sharing `user.status == "active"` and `KycStatus.APPROVED` checks -- keeps test `Settings` defaults valid and enforces `AD-9` without synthetic amounts.
- [x] `src/paysplit/adapters/payment/port.py`, `paystack.py`, & `__init__.py` -- Define `PaymentProvider` protocol, `PaymentProviderError`, `VirtualAccountResult`, `PayInWebhookEvent`, `SimulatedPayInEvent`, and `PaystackPaymentAdapter` (customer + DVA creation, HMAC-SHA512 signature check, `charge.success` parsing, non-production `simulate_pay_in`) -- isolates Paystack behind port (`INV-13`).
- [x] `src/paysplit/modules/collection_accounts/models.py`, `src/paysplit/modules/salary/models.py`, `alembic/versions/0004_salary_collection.py`, & `alembic/env.py` -- Create `CollectionAccount` and `SalaryPayment` models, Alembic migration `0004_salary_collection` (revising `0003_ledger_core`), and register both models in `alembic/env.py` -- establishes schema and `provider_reference` uniqueness (`INV-1`, `INV-5`).
- [x] `src/paysplit/modules/collection_accounts/service.py`, `schemas.py`, & `router.py` -- Implement two-phase `provision_collection_account` (TX1 `salary` ledger + `pending`, lock-free Paystack HTTP, TX2 `active`/`failed`) and `get_collection_account`, plus `POST /salary-account` and `GET /salary-account` -- delivers `E02-REQ-05` and `AD-2`/`AD-9`.
- [x] `src/paysplit/modules/salary/service.py`, `src/paysplit/modules/webhooks/router.py`, `src/paysplit/modules/auth/dependencies.py`, `src/paysplit/worker.py`, & `src/paysplit/main.py` -- Implement `process_pay_in_webhook` (known account: `SalaryPayment` + `plan_salary_pay_in` + `post_plan` + `enqueue_job("execute_split")`; unknown: `unmatched` + `AuditLog`), add `POST /webhooks/payments` to `webhooks/router.py` & `PUBLIC_ROUTES`, filter `worker.py` `_claim_next_job` to `REGISTERED_JOB_TYPES`, and wire `payment_provider` + `collection_accounts_router` in `main.py` -- delivers `E02-REQ-06`, `E02-REQ-07`, `AD-10`.
- [x] `tests/conftest.py`, `tests/fakes.py`, `tests/unit/test_paystack_adapter.py`, & `tests/integration/test_salary_collection.py` -- Register new tables in `conftest.py`, add `FakePaymentProvider` in `tests/fakes.py`, unit-test Paystack adapter & `simulate_pay_in()`, and add real-Postgres integration + 5-thread concurrent webhook replay tests covering all I/O Matrix rows and `verify_account()` -- proves `E02-REQ-08`, `OKR-1`, `OKR-2`, `OKR-4`.

**Acceptance Criteria:**
- E02-REQ-05: WHEN a KYC-approved user calls `POST /api/v1/salary-account`, the system shall idempotently provision a Paystack virtual account and `salary` ledger account, returning `201` then `200`, while rejecting unverified users with `403 KYC_REQUIRED`.
- E02-REQ-06: WHEN `POST /api/v1/webhooks/payments` receives an invalid signature or duplicate `event_key`, the system shall return `401 INVALID_WEBHOOK_SIGNATURE` or `200 {duplicate: true}` without mutating balances.
- E02-REQ-07 / E02-REQ-08 / OKR-1 / OKR-2: WHEN `simulate_pay_in()` or 5 concurrent signed pay-in webhooks target PostgreSQL, the system shall persist 1 `salary_payments` row, 1 `salary` ledger credit with 0 `verify_account()` drift, and 1 `pending` `execute_split` job.

## Implementation Notes

## Plan Change Log

## Review Triage Log

- **Pass 1 (`quick`)**: high=0, medium=0, low=0, false=0, maybe-false=0
  - No findings reported.

## Design Notes

- **Two-phase provisioning (`AD-9`):** `provision_collection_account` releases the request's `db` session (`db.expunge(user); db.rollback()`) and uses `session_factory` for TX1 (`pending` + `create_user_ledger_account`), calls `PaymentProvider.create_virtual_account()` with no open DB transaction, then runs TX2 (`active` or `failed` + `502 PAYMENT_PROVIDER_ERROR`).
- **Provider event vs `provider_reference` dedupe:** `webhooks/router.py` deduplicates `ProviderEvent(provider, event_key)` via savepoint first; `salary/service.py` also guards `SalaryPayment(provider_reference)` so distinct `event_key`s carrying the same `provider_reference` cannot double-credit.
- **Paystack webhook secret fallback:** `PaystackPaymentAdapter.verify_webhook_signature` uses `PAYSTACK_WEBHOOK_SECRET or PAYSTACK_SECRET_KEY`, matching Paystack's convention where the secret key signs webhooks unless overridden.

## Verification

**Commands:**
- `uv run ruff check .` -- expected: exit 0, 0 lint errors
- `uv run mypy src/paysplit/core` -- expected: exit 0, strict type check passes
- `uv run pytest tests/unit/test_paystack_adapter.py tests/security/test_route_enumeration.py` -- expected: all unit & route-security tests pass
- `uv run alembic upgrade head` -- expected: migrates cleanly to `0004_salary_collection`
- `uv run pytest tests/integration/test_salary_collection.py` -- expected: all real-Postgres provisioning, webhook, `simulate_pay_in()`, and 5-thread concurrent replay tests pass
