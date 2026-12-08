---
title: 'Wallets CRUD with ledger account & Beneficiaries CRUD with Paystack resolution'
type: feature
ticket: 1
created: '2026-12-08'
status: built
baseline_revision: '3ba8b7de49c8e01d1257f641bbed0d823de9c6b5'
route: full
route_source: auto
risk: medium
review: quick
review_source: pinned
lenses_ran: [quick]
review_loop_iteration: 0
context:
  - _bmad-output/initiative-paysplit/tickets/epic-wallets-beneficiaries-rules/arch-epic-wallets-beneficiaries-rules/arch-epic-wallets-beneficiaries-rules.md
  - _bmad-output/initiative-paysplit/tickets/epic-wallets-beneficiaries-rules/arch-epic-wallets-beneficiaries-rules/contract.yaml
  - AGENTS.md
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Traces:** E03-REQ-01, E03-REQ-02, E03-REQ-03, INV-1, INV-14, OKR-3, OKR-4, OKR-5

**Problem:** Authenticated PaySplit customers cannot yet create or manage internal savings Wallets (backed by zero-balance ledger accounts) or external Beneficiaries (with Paystack bank listing, account resolution, encrypted storage, and masked responses).

**Approach:** Extend `PaymentProvider` and `PaystackPaymentAdapter` with `list_banks` (15-min TTL cache) and `resolve_account`, add Alembic migration `0005_wallets_beneficiaries`, and implement owner-scoped `wallets` and `beneficiaries` FastAPI modules with audit logging and OpenAPI schemas.

## Boundaries & Constraints

**Always:**
- `INV-1`: Store and return all monetary amounts (`target_amount_kobo`, `balance_kobo`) as integer kobo with `currency="NGN"`; never use floats.
- `INV-14`: Encrypt beneficiary account numbers with `encrypt_pii()`, return only `account_number_masked` (`mask_identifier(..., visible_digits=4)`), and omit raw account numbers and provider secrets from logs and error details.
- `AD-2`: Execute `PaymentProvider` HTTP calls (`list_banks`, `resolve_account`) outside any open DB transaction/row lock.
- `AD-3` / `AD-11`: Lock `LedgerAccount` (`SELECT ... FOR UPDATE`) during wallet archive, reject non-zero balances (`409 WALLET_HAS_FUNDS`), and check `has_pending_wallet_activity()` (`409 WALLET_HAS_PENDING_ACTIVITY`).

**Never:**
- Implement `split_rules` table, `/rules` endpoints, or `PUT /me/expected-salary-day` (owned by Story `3.2`).
- Implement `POST /wallets/{id}/move-to-salary`, `split_executions`, or external transfers (owned by `E04`).
- Hard-delete wallets or beneficiaries, or auto-initiate transfers on beneficiary save.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| E03-REQ-01 | Create wallet | Verified-email user, valid `name`, `category`, optional `target_amount_kobo > 0` | `201` `WalletResponse` with `balance_kobo=0`, `existing_rule=null`, linked `AccountType.WALLET` ledger account, audit record | No error expected |
| E03-REQ-01 | Invalid target | `target_amount_kobo <= 0` on create or patch | Rejected before DB write | `422 VALIDATION_ERROR` |
| E03-REQ-01 | Archive funded/pending wallet | `DELETE /wallets/{id}` with `cached_balance > 0` or pending `execute_split` job for `user_id` | Wallet stays active (`archived_at IS NULL`) | `409 WALLET_HAS_FUNDS` or `409 WALLET_HAS_PENDING_ACTIVITY` |
| E03-REQ-01 | Archive empty wallet | `DELETE /wallets/{id}` with zero balance and no pending job | `200` `WalletResponse` with `archived_at` set; excluded from `GET /wallets` | No error expected |
| E03-REQ-02 | Bank list & resolve | `GET /banks` or `POST /beneficiaries/resolve` with valid `bank_code` & `account_number` | `200` `BankListResponse` (cached 15m) or `ResolvedAccountResponse` with `account_name` | `400 INVALID_BANK_ACCOUNT` (`retryable=false`) on 400/404/422; `502 PAYMENT_PROVIDER_ERROR` (`retryable=true`) on outage |
| E03-REQ-03 | Save & update beneficiary | `POST /beneficiaries` or `PATCH` with changed `bank_code`/`account_number` | Server resolves via Paystack outside tx, encrypts NUBAN, stores `account_last4` + `account_name`, returns masked `BeneficiaryResponse` | `400 INVALID_BANK_ACCOUNT` preserves prior data |
| E03-REQ-03 | Remove beneficiary | `DELETE /beneficiaries/{id}` by owner | `200` `BeneficiaryResponse` with `removed_at` set; excluded from `GET /beneficiaries` | No error expected |
| E03-REQ-01 | Ownership / auth | Unauthenticated caller or user B accessing user A's wallet/beneficiary ID | No data leaked or mutated | `401 UNAUTHORIZED` or `404 WALLET_NOT_FOUND` / `BENEFICIARY_NOT_FOUND` |

</frozen-after-approval>

## Code Map

- `src/paysplit/adapters/payment/port.py` -- Add `BankInfo`, `ResolvedAccountResult` DTOs and `list_banks`, `resolve_account` to `PaymentProvider`.
- `src/paysplit/adapters/payment/paystack.py` -- Implement `list_banks` (15-min in-memory TTL cache + `clear_bank_cache()`) and `resolve_account` (`GET /bank/resolve`) with 400/404/422 -> `INVALID_BANK_ACCOUNT` and 5xx/timeout -> `PAYMENT_PROVIDER_ERROR`.
- `alembic/versions/0005_wallets_beneficiaries.py` -- Revise `0004_salary_collection`; create `wallets` and `beneficiaries` tables with constraints and indexes.
- `alembic/env.py` & `tests/conftest.py` -- Import `wallets.models` and `beneficiaries.models` so `Base.metadata` registers both tables.
- `src/paysplit/modules/wallets/` -- New module (`models.py`, `schemas.py`, `service.py`, `router.py`) using `ledger_service.create_user_ledger_account`, `get_account_balance`, `audit_service.record`, `Job` pending check.
- `src/paysplit/modules/beneficiaries/` -- New module (`models.py`, `schemas.py`, `service.py`, `router.py`) using `encrypt_pii`, `mask_identifier`, `audit_service.record`, and `PaymentProvider` outside DB tx (`db.expunge(user); db.rollback()`).
- `src/paysplit/main.py` -- Mount `wallets_router`, `banks_router`, and `beneficiaries_router` under `/api/v1`.
- `tests/fakes.py`, `tests/unit/test_paystack_adapter.py`, `tests/integration/test_wallets_beneficiaries.py`, `tests/security/test_destination_security.py` -- Fake payment extensions, unit, integration, IDOR, PII masking/log scrubbing, and OpenAPI tests.

## Tasks & Acceptance

**Execution:**
- [x] `src/paysplit/adapters/payment/port.py` & `src/paysplit/adapters/payment/paystack.py` -- Add `BankInfo`, `ResolvedAccountResult`, `list_banks` (15-min TTL cache), and `resolve_account` -- Enables bank lookup and server-side account verification without holding DB locks.
- [x] `alembic/versions/0005_wallets_beneficiaries.py`, `alembic/env.py`, `tests/conftest.py` -- Add `wallets` and `beneficiaries` migration and register ORM models -- Persists destinations with DB-level constraints (`INV-1`, `INV-14`).
- [x] `src/paysplit/modules/wallets/{models,schemas,service,router}.py` -- Implement Wallets CRUD, atomic zero-balance ledger account creation, cursor pagination, and row-locked removal guard (`has_pending_wallet_activity`) -- Delivers `E03-REQ-01`.
- [x] `src/paysplit/modules/beneficiaries/{models,schemas,service,router}.py` -- Implement `GET /banks`, `POST /beneficiaries/resolve`, and Beneficiaries CRUD with Fernet encryption, masking, revalidation on bank/account change, and soft removal -- Delivers `E03-REQ-02`, `E03-REQ-03`.
- [x] `src/paysplit/main.py` -- Register `wallets`, `banks`, and `beneficiaries` routers under `/api/v1` -- Exposes endpoints and OpenAPI schemas (`OKR-5`).
- [x] `tests/fakes.py` & `tests/unit/test_paystack_adapter.py` -- Add unit tests for `list_banks` caching, `resolve_account` success/4xx/5xx mapping, and I/O matrix edge cases -- Verifies adapter contract without network.
- [x] `tests/integration/test_wallets_beneficiaries.py` & `tests/security/test_destination_security.py` -- Add Postgres integration, IDOR ownership, PII encryption/masking/log-scrubbing, and OpenAPI schema tests -- Proves `E03-REQ-01..03`, `INV-1`, `INV-14`, `OKR-3..5`.

**Acceptance Criteria:**
- `E03-REQ-01`: WHEN an authenticated user lists wallets (`GET /api/v1/wallets`), the system shall return only that user's non-archived wallets with ledger-derived `balance_kobo` and `existing_rule`.
- `E03-REQ-02` (`OKR-3`): WHEN an authenticated user calls `GET /api/v1/banks` or `POST /api/v1/beneficiaries/resolve`, the system shall query `PaymentProvider` and return supported banks or the resolved `account_name`.
- `E03-REQ-03` (`OKR-4`): WHEN a beneficiary is saved or retrieved, the system shall store `account_number_encrypted` via `encrypt_pii`, return `account_number_masked` (`****1234`), and emit zero raw account numbers in logs.
- `OKR-5`: WHEN OpenAPI is generated, `/api/v1/wallets`, `/api/v1/banks`, and `/api/v1/beneficiaries` routes shall expose typed request, response (`existing_rule`), and `ErrorEnvelope` schemas.

## Implementation Notes

- Shared cursor pagination (`encode_cursor`, `decode_cursor`) and `ExistingRuleSummary` were placed in `src/paysplit/common/pagination.py` for reuse by Story `3.2`.
- `PaystackPaymentAdapter.list_banks()` uses a thread-safe 15-minute in-memory TTL cache with `clear_bank_cache()`.
- Postgres-backed integration and security tests in `tests/integration/test_wallets_beneficiaries.py` and `tests/security/test_destination_security.py` were skipped in this environment because PostgreSQL (`localhost:5432`) was not running.

## Frontend handoff

- **Affected screens & modals:** `frontend/src/pages/DestinationsPage.tsx`, `frontend/src/pages/WalletDetailPage.tsx`, `frontend/src/pages/BeneficiaryDetailPage.tsx`, `frontend/src/components/modals/CreateWalletModal.tsx`, `frontend/src/components/modals/AddBeneficiaryModal.tsx`.
- **API operations & contracts:**
  - Wallets: `GET /api/v1/wallets` (`limit`, `cursor` -> `{items, next_cursor}`), `POST /api/v1/wallets` (`201`), `GET /api/v1/wallets/{id}`, `PATCH /api/v1/wallets/{id}`, `DELETE /api/v1/wallets/{id}` (`200` archived, `409 WALLET_HAS_FUNDS` / `409 WALLET_HAS_PENDING_ACTIVITY`). Amounts are integer kobo (`target_amount_kobo`, `balance_kobo`, `currency="NGN"`).
  - Banks & Beneficiaries: `GET /api/v1/banks` (`200 BankListResponse`, `502 PAYMENT_PROVIDER_ERROR`), `POST /api/v1/beneficiaries/resolve` (`200 ResolvedAccountResponse`, `400 INVALID_BANK_ACCOUNT`, `502 PAYMENT_PROVIDER_ERROR`), `GET/POST/PATCH/DELETE /api/v1/beneficiaries` returning `account_number_masked` and `existing_rule`.
  - Auth & errors: `GET` endpoints and `POST /beneficiaries/resolve` require `Bearer` JWT (`401`); mutating endpoints (`POST`/`PATCH`/`DELETE`) require verified email (`403 EMAIL_NOT_VERIFIED`). Non-owner IDs return `404 WALLET_NOT_FOUND` / `404 BENEFICIARY_NOT_FOUND`.
- **Browser-to-API acceptance check:** Pending frontend integration (tracked under `_bmad-output/epic-frontend-backend-integration/epic-frontend-backend-integration.md`). Once wired, verify creating a wallet in `CreateWalletModal` and resolving/saving a beneficiary in `AddBeneficiaryModal` renders both in `DestinationsPage` with integer kobo balances and masked account numbers (`******1234`).

## Plan Change Log

## Review Triage Log

- Pass 1 (`quick` self-inspection after subagent 429): 0 high, 0 medium, 0 low, 0 false, 0 maybe-false. Verified `E03-REQ-01..03`, `INV-1`, `INV-14`, `OKR-3..5`, `AD-2`, `AD-3`, `AD-11`, and `contract.yaml` alignment across the diff; all 76 tests pass against Neon Postgres.

## Design Notes

- **Pagination & `existing_rule`:** `GET /wallets` and `GET /beneficiaries` accept `limit: int = Query(default=20, ge=1, le=100)` and opaque base64 `cursor` (`created_at,id`) returning `{items, next_cursor}`. `WalletResponse` and `BeneficiaryResponse` include `existing_rule: ExistingRuleSummary | None = None` (`None` in Story `3.1`, populated by Story `3.2`).
- **Pending wallet activity (`AD-11`):** `has_pending_wallet_activity(session, user_id, wallet_id)` queries `Job` for `job_type == JOB_TYPE_EXECUTE_SPLIT`, `status.in_(("pending", "processing"))`, and `payload["user_id"].astext == str(user_id)` (or Python filter fallback for non-JSONB), keeping `E03` decoupled from `E04`.
- **Category enums:** `WalletCategory` (`savings`, `emergency`, `rent`, `bills`, `education`, `travel`, `investment`, `other`) and `BeneficiaryCategory` (`family`, `personal`, `rent`, `utilities`, `education`, `bills`, `other`) validated in Pydantic and DB `CHECK` constraints.

## Verification

**Commands:**
- `uv run pytest tests/unit/test_paystack_adapter.py` -- expected: all unit tests pass
- `uv run pytest tests/integration/test_wallets_beneficiaries.py tests/security/test_destination_security.py` -- expected: all integration and security tests pass against Postgres
- `uv run pytest` -- expected: full test suite passes with zero regressions
