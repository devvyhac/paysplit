---
title: "E03: Wallets, Beneficiaries & Split Rules — Epic Technical Design"
template: arch-epic
label: "Epic Technical Design"
version: 1.1.0
category: delivery
status: final
created: "2026-12-08"
updated: "2026-12-08"
sources:
  - _bmad-output/initiative-paysplit/tickets/epic-wallets-beneficiaries-rules/epic-wallets-beneficiaries-rules.md
  - _bmad-output/initiative-paysplit/tickets/epic-wallets-beneficiaries-rules/tickets/story-wallets-crud-with-ledger-account-beneficiaries-crud-with-pay.md
  - _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md
  - docs/PaySplit Backend Master Build Specification for AI Agents.md
---

# E03: Wallets, Beneficiaries & Split Rules — Epic Technical Design

## Table of Contents

- [Context and inherited spine](#context-and-inherited-spine)
- [Codebase grounding](#codebase-grounding)
- [Story seam contracts](#story-seam-contracts)
- [Data schema and migrations](#data-schema-and-migrations)
- [Component and state flows](#component-and-state-flows)
- [Invariants and decisions](#invariants-and-decisions)
- [Spine impact and deferred](#spine-impact-and-deferred)
- [Open questions](#open-questions)

## Context and inherited spine

This technical design governs [E03: Wallets, Beneficiaries & Split Rules](../epic-wallets-beneficiaries-rules.md), delivering capability `CAP-3` against [PaySplit — Architecture Spine](../../../arch-spine-paysplit/arch-spine-paysplit.md).

- **Driving requirements:** `E03-REQ-01` (Wallets CRUD & protection), `E03-REQ-02` (Bank list & account resolution), `E03-REQ-03` (Beneficiaries CRUD & PII masking), `E03-REQ-04` (Split rules CRUD & uniqueness), `E03-REQ-05` (Rule lifecycle & KYC gate), `E03-REQ-06` (Expected salary date).
- **Target OKRs:** `OKR-3` (Live Flutterwave bank list & account resolution), `OKR-4` (Unverified users blocked from rule activation; encrypted beneficiary account numbers, masked DTOs, audit logs, zero IDOR), `OKR-5` (OpenAPI schemas, error codes, save-and-create-rule flow metadata).
- **Binding invariants:** Integer money in kobo (`INV-1`), Backend KYC gating (`INV-8`), Single non-deleted rule per destination (`INV-9`), Secrets and PII protection (`INV-14`).
- **Inherited spine decisions (read-only):** Pure-Python core behind provider ports (`AD-1`), Sync SQLAlchemy 2.0 with lock-free external I/O (`AD-2`), Row-locked double-entry ledger with atomic cache (`AD-3`), DB-enforced idempotency and transactional outbox (`AD-4`), Centralized backend KYC gate and encrypted PII (`AD-6`).

## Codebase grounding

| Area | Live Module / File | Existing Capability & Seam |
| --- | --- | --- |
| Payment port & Flutterwave | [port.py](../../../../../../src/paysplit/adapters/payment/port.py), [flutterwave.py](../../../../../../src/paysplit/adapters/payment/flutterwave.py) | `PaymentProvider` protocol and `FlutterwavePaymentAdapter` (`_request` with timeout/4xx/5xx mapping); needs `list_banks` and `resolve_account`. |
| Ledger service | [service.py](../../../../../../src/paysplit/modules/ledger/service.py) | `create_user_ledger_account(session, user_id, AccountType.WALLET, "NGN")` and `get_account_balance(session, account_id)`. |
| KYC gate | [service.py](../../../../../../src/paysplit/modules/kyc/service.py) | `assert_kyc_approved(session, user, action=...)` enforces `user.status == "active"` and `KycStatus.APPROVED` without synthetic kobo amounts (`AD-9`). |
| PII & masking | [security.py](../../../../../../src/paysplit/common/security.py) | `encrypt_pii()`, `decrypt_pii()`, `mask_identifier(value, visible_digits=4)`. |
| Users & salary day | [models.py](../../../../../../src/paysplit/modules/users/models.py), [router.py](../../../../../../src/paysplit/modules/users/router.py) | `UserProfile.expected_salary_day` (`1..31` check) and `UpsertProfileRequest` already exist; add `PUT /me/expected-salary-day` and next-date helper. |
| Worker jobs | [worker.py](../../../../../../src/paysplit/worker.py) | `Job` model with `JOB_TYPE_EXECUTE_SPLIT = "execute_split"` (`status IN ('pending', 'processing')`) used by `has_pending_wallet_activity()`. |

## Story seam contracts

Machine-readable contracts for `E03`, `E04`, and `frontend/` are recorded in [contract.yaml](./contract.yaml).

### `PaymentProvider` port additions (`src/paysplit/adapters/payment/port.py`)

- `list_banks(country: str = "nigeria") -> list[BankInfo]`: Returns active supported banks (`name`, `code`, `slug`, `currency`, `active`). Cached in-memory with a 15-minute TTL at the adapter/service boundary; raises `PaymentProviderError` (`502`/`503`, `retryable=True`) on outage.
- `resolve_account(account_number: str, bank_code: str) -> ResolvedAccountResult`: Calls Flutterwave `POST /v3/accounts/resolve` outside any DB transaction (`AD-2`). Returns `account_number`, `account_name`, `bank_code`. Maps Flutterwave `400`/`404`/`422` to `400 INVALID_BANK_ACCOUNT` (`retryable=False`) and transport/`5xx` to `502 PAYMENT_PROVIDER_ERROR` (`retryable=True`).

### HTTP endpoints (mounted under `/api/v1`)

| Endpoint | Auth & Gate | Request / Query | Response & Status |
| --- | --- | --- | --- |
| `POST /wallets` | `require_verified_email` | `name`, `category`, `description?`, `target_amount_kobo?` (> 0) | `201` `WalletResponse` (zero-balance `wallet` ledger account, `existing_rule: null`) |
| `GET /wallets` | `current_user` | Pagination (`limit`, `cursor?`), excludes `archived_at IS NOT NULL` | `200` list of `WalletResponse` with ledger-derived `balance_kobo` and `existing_rule` |
| `GET /wallets/{id}`, `PATCH /wallets/{id}` | `current_user` (owner-scoped) | `PATCH`: `name?`, `category?`, `description?`, `target_amount_kobo?` | `200` `WalletResponse`; `404 WALLET_NOT_FOUND` on missing or non-owner |
| `DELETE /wallets/{id}` | `require_verified_email` (owner-scoped) | None | `200` archived `WalletResponse`; `409 WALLET_HAS_FUNDS` or `409 WALLET_HAS_PENDING_ACTIVITY` |
| `GET /banks` | `current_user` | `country=nigeria` (optional) | `200` `BankListResponse`; `502 PAYMENT_PROVIDER_ERROR` on outage |
| `POST /beneficiaries/resolve` | `current_user` | `bank_code`, `account_number` | `200` `ResolvedAccountResponse`; `400 INVALID_BANK_ACCOUNT` or `502 PAYMENT_PROVIDER_ERROR` |
| `POST /beneficiaries` | `require_verified_email` | `name`, `category`, `bank_code`, `bank_name`, `account_number`, `narration?` | `201` `BeneficiaryResponse` (server-verified `account_name`, encrypted storage, masked `account_number_masked`, `existing_rule: null`) |
| `GET /beneficiaries`, `GET /beneficiaries/{id}` | `current_user` (owner-scoped) | Excludes `removed_at IS NOT NULL` | `200` masked `BeneficiaryResponse` with `existing_rule`; `404 BENEFICIARY_NOT_FOUND` |
| `PATCH /beneficiaries/{id}`, `DELETE /beneficiaries/{id}` | `require_verified_email` (owner-scoped) | `PATCH` re-resolves via Flutterwave if `bank_code` or `account_number` changes | `200` masked `BeneficiaryResponse` (with `removed_at` set on delete) |
| `POST /rules`, `GET /rules`, `GET/PATCH/DELETE /rules/{id}` | `current_user` / `require_verified_email` | `destination_type`, `wallet_id?`, `beneficiary_id?`, `method`, `value`, `priority` (`1..10`) | `201`/`200` `SplitRuleResponse`; `409 RULE_ALREADY_EXISTS_FOR_DESTINATION` (includes `existing_rule_id`) |
| `POST /rules/{id}/activate`, `pause`, `resume` | `require_verified_email` + `assert_kyc_approved` on `activate`/`resume` | Empty body | `200` `SplitRuleResponse`; `403 KYC_REQUIRED` if unverified; `409 INVALID_RULE_TRANSITION` |
| `PUT /me/expected-salary-day` | `require_verified_email` | `expected_salary_day` (`1..31`) | `200` `{expected_salary_day, next_expected_salary_date}` (month-end fallback) |

## Data schema and migrations

Migration `0005_wallets_beneficiaries_rules.py` revises `0004_salary_collection` and creates `wallets`, `beneficiaries`, and `split_rules`.

```mermaid
erDiagram
    users ||--o{ wallets : owns
    users ||--o{ beneficiaries : owns
    users ||--o{ split_rules : owns
    ledger_accounts ||--|| wallets : backs
    wallets ||--o| split_rules : "max 1 non-deleted"
    beneficiaries ||--o| split_rules : "max 1 non-deleted"
```

### `wallets`

| Column | Type & Constraints | Purpose |
| --- | --- | --- |
| `id` | `UUID` PK | Server-generated UUID |
| `user_id` | `UUID` FK -> `users.id` (`RESTRICT`), `NOT NULL`, index | Owner isolation |
| `ledger_account_id` | `UUID` FK -> `ledger_accounts.id` (`RESTRICT`), `UNIQUE`, `NOT NULL` | Backing zero-balance `wallet` ledger account |
| `name`, `category`, `description` | `VARCHAR(100)`, `VARCHAR(32)` CHECK, `TEXT NULL` | Purpose metadata |
| `target_amount_kobo` | `BIGINT NULL`, `CHECK (> 0)` | Optional integer kobo savings target (`INV-1`) |
| `currency` | `VARCHAR(3)` `NOT NULL` (default `"NGN"`) | ISO currency |
| `archived_at` | `TIMESTAMPTZ NULL` | Soft-archive timestamp preserving history |
| `created_at`, `updated_at` | `TIMESTAMPTZ NOT NULL` | `TimestampMixin` |

### `beneficiaries`

| Column | Type & Constraints | Purpose |
| --- | --- | --- |
| `id` | `UUID` PK | Server-generated UUID |
| `user_id` | `UUID` FK -> `users.id` (`RESTRICT`), `NOT NULL`, index | Owner isolation |
| `name`, `category` | `VARCHAR(100)`, `VARCHAR(32)` CHECK | Display label & category |
| `bank_code`, `bank_name` | `VARCHAR(32)`, `VARCHAR(128)` `NOT NULL` | Resolved bank details |
| `account_number_encrypted` | `TEXT NOT NULL` | Fernet-encrypted NUBAN (`INV-14`) |
| `account_last4` | `VARCHAR(4) NOT NULL` | Masked display suffix |
| `account_name`, `narration` | `VARCHAR(255) NOT NULL`, `VARCHAR(255) NULL` | Flutterwave-verified account name & narration |
| `provider_recipient_reference` | `VARCHAR(128) NULL` | Optional Flutterwave transfer recipient code (`E04`) |
| `removed_at` | `TIMESTAMPTZ NULL` | Soft-removal timestamp preserving history |
| `created_at`, `updated_at` | `TIMESTAMPTZ NOT NULL` | `TimestampMixin` |

### `split_rules`

| Column | Type & Constraints | Purpose |
| --- | --- | --- |
| `id` | `UUID` PK | Server-generated UUID |
| `user_id` | `UUID` FK -> `users.id` (`RESTRICT`), `NOT NULL`, index | Owner isolation |
| `name` | `VARCHAR(100) NOT NULL` | Rule label |
| `destination_type` | `VARCHAR(16) NOT NULL` (`wallet \| beneficiary`) | Target discriminator |
| `wallet_id`, `beneficiary_id` | `UUID NULL` FKs (`RESTRICT`), mutually exclusive CHECK | Target destination |
| `method`, `value` | `VARCHAR(16)` (`fixed \| percentage`), `BIGINT` CHECK | Kobo (> 0) or basis points (`1..10000`) (`INV-1`) |
| `priority` | `SMALLINT NOT NULL` (`CHECK 1..10`) | Deterministic split execution order |
| `status` | `VARCHAR(16) NOT NULL` (`draft \| active \| paused \| deleted`) | Rule lifecycle state |
| `deleted_at` | `TIMESTAMPTZ NULL` | Soft-delete timestamp |
| `created_at`, `updated_at` | `TIMESTAMPTZ NOT NULL` | `TimestampMixin` |

Partial unique indexes enforce `INV-9`:
- `uq_split_rules_wallet_non_deleted` on `(wallet_id) WHERE wallet_id IS NOT NULL AND status != 'deleted'`
- `uq_split_rules_beneficiary_non_deleted` on `(beneficiary_id) WHERE beneficiary_id IS NOT NULL AND status != 'deleted'`

**Rollback safety:** `0005_wallets_beneficiaries_rules.py` `downgrade()` drops `split_rules`, `beneficiaries`, and `wallets` in reverse order with no impact on `0004_salary_collection`.

## Component and state flows

### 1. Wallet removal guard (`E03-REQ-01`, `AD-3`)

`DELETE /api/v1/wallets/{id}` locks the wallet's `LedgerAccount` (`SELECT ... FOR UPDATE`), verifies `cached_balance == 0`, checks `has_pending_wallet_activity(session, user_id, wallet_id)`, and sets `archived_at = now(UTC)` plus `audit_service.record(...)` in one transaction.

### 2. Beneficiary creation & update (`AD-2`, `INV-14`)

```mermaid
sequenceDiagram
    participant C as Client
    participant API as Beneficiaries Router/Service
    participant P as FlutterwavePaymentAdapter
    participant DB as PostgreSQL

    C->>API: POST /beneficiaries (bank_code, account_number)
    API->>P: resolve_account(account_number, bank_code) [no DB tx]
    alt Invalid bank details
        P-->>API: PaymentProviderError(400)
        API-->>C: 400 INVALID_BANK_ACCOUNT
    else Provider outage
        P-->>API: PaymentProviderError(502/503)
        API-->>C: 502 PAYMENT_PROVIDER_ERROR
    else Resolved
        P-->>API: ResolvedAccountResult(account_name)
        API->>DB: INSERT beneficiaries(encrypted, last4, account_name) + AuditLog
        API-->>C: 201 Masked BeneficiaryResponse (existing_rule: null)
    end
```

### 3. Split rule lifecycle (`INV-8`, `INV-9`)

```mermaid
stateDiagram-v2
    [*] --> draft: POST /rules (checks 1 non-deleted rule per destination)
    draft --> active: POST /rules/{id}/activate (assert_kyc_approved)
    active --> paused: POST /rules/{id}/pause
    paused --> active: POST /rules/{id}/resume (assert_kyc_approved)
    draft --> deleted: DELETE /rules/{id}
    active --> deleted: DELETE /rules/{id}
    paused --> deleted: DELETE /rules/{id}
```

## Invariants and decisions

### AD-11 — Explicit `has_pending_wallet_activity` removal guard
- **Binds:** E03, E04
- **Prevents:** Prematurely inventing `E04` `split_executions`/`transfers` tables in `E03`, while blocking unsafe deletion of wallets with queued salary splits.
- **Rule:** `wallets/service.py` must lock the wallet's `LedgerAccount` (`SELECT ... FOR UPDATE`), reject non-zero balances (`409 WALLET_HAS_FUNDS`), and call `has_pending_wallet_activity(session, user_id, wallet_id)` (checking `jobs` for `job_type == "execute_split"` with `status IN ('pending', 'processing')` for `user_id`, extensible by `E04` to check `split_executions` / `transfers`).
- **Why:** Keeps `E03` schema decoupled from `E04` while enforcing `E03-REQ-01` under row locks (`AD-3`).

### AD-12 — KYC-gated rule activation via `assert_kyc_approved` & DB destination uniqueness
- **Binds:** E03
- **Prevents:** Abusing `assert_can_disburse` with synthetic `1`-kobo amounts on `percentage` rules, and race conditions creating two active/draft rules for one destination.
- **Rule:** `rules/service.py` must gate `activate` and `resume` through `assert_kyc_approved(session, user, action="rule_activation")`, enforce `1..10` priority and `fixed > 0` / `percentage 1..10000` bps, and rely on partial unique indexes on `split_rules` to return `409 RULE_ALREADY_EXISTS_FOR_DESTINATION` with `existing_rule_id`.
- **Why:** Leaves `TransactionLimit` enforcement in `E04` execution while enforcing `INV-8` and `INV-9` at the database level.

### AD-13 — In-memory TTL bank list cache & `existing_rule` response metadata
- **Binds:** E03
- **Prevents:** Flutterwave rate-limiting on repeated `GET /banks` calls and extra round-trips for the frontend save-and-create-rule flow (`OKR-5`).
- **Rule:** `FlutterwavePaymentAdapter.list_banks()` (or a thin adapter-level cache) caches the bank list in-memory with a 15-minute TTL (bypassed or resettable in tests), and `WalletResponse` / `BeneficiaryResponse` include `existing_rule: {id, status} | null` for non-deleted rules.
- **Why:** Satisfies `OKR-3` live sandbox bank lookup and `OKR-5` client integration usability with minimal complexity.

## Spine impact and deferred

- **Spine impact:** Register `E03` [contract.yaml](./contract.yaml) in [arch-spine-paysplit.md](../../../arch-spine-paysplit/arch-spine-paysplit.md#contract-index) when convenient. No parent `AD-n` amendments required.
- **Deferred to `bmad-build` (Stories `3.1` & `3.2`):** Exact Pydantic field examples, pagination cursor encoding, and `expected_salary_day` month-end calculation helper (`calendar.monthrange`).
- **Deferred to `E04`:** Extending `has_pending_wallet_activity` with `split_executions` / `transfers` checks, `POST /wallets/{id}/move-to-salary`, and `TransactionLimit` enforcement during split execution.

## Open questions

None blocking Story `3.1` or `3.2` build.
