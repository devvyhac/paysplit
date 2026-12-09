---
title: "E02: Salary Collection & Ledger Core — Epic Technical Design"
template: arch-epic
label: "Epic Technical Design"
version: 1.1.0
category: delivery
status: final
created: "2026-12-08"
updated: "2026-12-08"
sources:
  - _bmad-output/initiative-paysplit/tickets/epic-salary-collection-ledger/epic-salary-collection-ledger.md
  - _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md
  - _bmad-output/initiative-paysplit/tickets/epic-salary-collection-ledger/tickets/story-pure-money-ledger-rules-immutable-postgresql-ledger-row-lock-plan.md
  - _bmad-output/initiative-paysplit/tickets/epic-salary-collection-ledger/tickets/story-paystack-virtual-collection-account-pay-in-webhook-sandbox-s.md
---

# E02: Salary Collection & Ledger Core — Epic Technical Design

> Provider update. Flutterwave v3 replaces the Paystack transport described in the original design below. Use a permanent NGN virtual account, the approved BVN or NIN, a stable `tx_ref`, and `verif-hash` plus server-side verification before posting money. The original design remains as implementation history. The [frontend handoff](../../../../epic-frontend-backend-integration/tickets/story-connect-salary-account.md#flutterwave-sandbox-verification) records the current setup and acceptance flow.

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

This technical design governs [E02: Salary Collection & Ledger Core](../epic-salary-collection-ledger.md), delivering capability `CAP-2` against [PaySplit — Architecture Spine](../../../arch-spine-paysplit/arch-spine-paysplit.md).

- **Driving requirements:** `E02-REQ-01` (Balanced posting & idempotency), `E02-REQ-02` (Ledger immutability), `E02-REQ-03` (Row locking & overdraft guard), `E02-REQ-04` (Linked reversals), `E02-REQ-05` (Virtual collection account provisioning), `E02-REQ-06` (Signed pay-in webhook intake), `E02-REQ-07` (Pay-in confirmation & job dispatch), `E02-REQ-08` (Concurrency & simulation).
- **Target OKRs:** `OKR-1` (100% balanced ledger `SUM(entries) == 0`, 0 negative balances, 0 cache drift), `OKR-2` (0 duplicate credits or `jobs` rows under 5x concurrent webhook replay), `OKR-3` (Paystack test-mode DVA & pay-in live), `OKR-4` (KYC-gated provisioning, raw-body HMAC webhook signatures).
- **Binding invariants:** Integer money in kobo (`INV-1`), Double-entry balance (`INV-2`), Ledger-derived balances (`INV-3`), Non-negative balances under row locks (`INV-4`), Idempotent money events (`INV-5`), Real sandbox integrations behind ports (`INV-13`).
- **Inherited spine decisions (read-only):** Pure-Python money core behind provider ports (`AD-1`), Sync SQLAlchemy 2.0 with lock-free external I/O (`AD-2`), Row-locked double-entry ledger with atomic cache (`AD-3`), DB-enforced idempotency and transactional outbox (`AD-4`), Centralized backend KYC gate and encrypted PII (`AD-6`), Neon pooled runtime and adaptive worker polling (`AD-8`).

## Codebase grounding

Story 1 (`2.1`) is already built on disk (`status: built`, `state: review`). Story 2 (`2.2`) builds directly on the following live modules:

| Area | Live Module / File | Existing Capability & Seam |
| --- | --- | --- |
| Pure money & rules | [money.py](../../../../../../src/paysplit/core/money.py), [ledger_rules.py](../../../../../../src/paysplit/core/ledger_rules.py) | `Money(amount_kobo, currency)`, `AccountType`, `validate_posting_entries()`, and `plan_salary_pay_in()` are implemented under `mypy --strict` with zero framework imports (`AD-1`). |
| Ledger persistence | [models.py](../../../../../../src/paysplit/modules/ledger/models.py), [service.py](../../../../../../src/paysplit/modules/ledger/service.py), [0003_ledger_core.py](../../../../../../alembic/versions/0003_ledger_core.py) | `LedgerAccount`, `LedgerTransaction`, `LedgerEntry` with `BEFORE UPDATE OR DELETE` triggers, `get_or_create_system_account()`, `create_user_ledger_account()`, `post_transaction()`, `verify_account()`, and `reverse_transaction()`. |
| KYC & eligibility gate | [kyc_types.py](../../../../../../src/paysplit/core/kyc_types.py), [service.py](../../../../../../src/paysplit/modules/kyc/service.py) | `assert_can_disburse(session, user, amount_kobo, kind)` enforces `user.status == "active"`, `KycStatus.APPROVED`, and `TransactionLimit`; currently rejects `amount_kobo <= 0`. |
| Webhook dedupe | [models.py](../../../../../../src/paysplit/modules/webhooks/models.py), [router.py](../../../../../../src/paysplit/modules/webhooks/router.py) | `ProviderEvent` (`uq_provider_events_provider_key`) and `POST /webhooks/kyc` pattern: raw-body HMAC verification, `scrub_value()` payload logging, and savepoint-guarded insert returning `200` on duplicate. |
| Outbox & worker | [worker.py](../../../../../../src/paysplit/worker.py) | `Job` model (`status`, `idempotency_key`, `payload`, `attempts`) claimed via `FOR UPDATE SKIP LOCKED` for `send_email` and `kyc_notification`. |
| Config & app factory | [config.py](../../../../../../src/paysplit/common/config.py), [main.py](../../../../../../src/paysplit/main.py) | Typed Pydantic `Settings`; `create_app()` wires adapters to `app.state` and mounts feature routers. |

## Story seam contracts

Machine-readable contracts for sibling epics (`E03`, `E04`, `E05`, `E06`) and external webhooks are recorded in [contract.yaml](./contract.yaml).

### `PaymentProvider` port (`src/paysplit/adapters/payment/port.py`)

- `create_virtual_account(user_id, email, first_name, last_name, phone) -> VirtualAccountResult`: Creates or fetches a Paystack customer and assigns a dedicated virtual account (`provider_customer_id`, `provider_account_id`, `account_number`, `bank_name`, `account_name`, `currency`). Raises `PaymentProviderError` on transport/API failure.
- `verify_webhook_signature(raw_body: bytes, signature: str | None) -> bool`: Constant-time HMAC-SHA512 check against `raw_body` using `PAYSTACK_WEBHOOK_SECRET` (defaulting to `PAYSTACK_SECRET_KEY` when unset).
- `parse_pay_in_webhook(payload: dict[str, Any]) -> PayInWebhookEvent`: Normalizes Paystack `charge.success` (dedicated account channel) into `provider_reference`, `event_key`, `account_number`, `amount_kobo` (`int`), `currency`, `paid_at`, and `is_confirmed_pay_in`.
- `simulate_pay_in(account_number: str, amount_kobo: int, currency: str = "NGN", reference: str | None = None) -> SimulatedPayInEvent`: Test-mode helper (`APP_ENV != "production"`) that builds a signed Paystack `charge.success` payload and signature for delivery to `POST /webhooks/payments`.

### HTTP endpoints

| Endpoint | Auth & Gate | Request / Query | Response & Status |
| --- | --- | --- | --- |
| `POST /salary-account` | `current_user`, `require_verified_email`, `assert_kyc_approved` | Empty body (or optional `{}`) | `201` on new `active` provision, `200` if already `active`; `403 KYC_REQUIRED`; `502 PAYMENT_PROVIDER_ERROR` if Paystack fails (row saved as `failed` for retry). |
| `GET /salary-account` | `current_user` | None | `200` with `id`, `status`, `provider`, `account_number` (full virtual NUBAN for employer sharing), `bank_name`, `account_name`, `currency`, `ledger_account_id`, `last_error`; `404` if not provisioned. |
| `POST /webhooks/payments` | `public_route` + raw-body HMAC-SHA512 (`X-Paystack-Signature`) | Raw Paystack JSON event | `401 INVALID_WEBHOOK_SIGNATURE` on bad/missing signature; `200` with `duplicate: true` on `ProviderEvent` conflict; `200` with `outcome: "credited" \| "unmatched" \| "ignored"` otherwise. |

### KYC provisioning gate (`src/paysplit/modules/kyc/service.py`)

Add `assert_kyc_approved(session: Session, user: User, *, action: str) -> None` sharing the exact `user.status == "active"` and `KycStatus.APPROVED` check (and `KYC_REQUIRED` + `next_step` error payload) with `assert_can_disburse`, without requiring `amount_kobo > 0`.

### Worker outbox seam (`execute_split` job)

On confirmed pay-in, `salary` enqueues `Job(job_type="execute_split", idempotency_key=f"split:{salary_payment.id}", payload={"salary_payment_id": str(salary_payment.id), "user_id": str(user_id), "amount_kobo": amount_kobo, "currency": currency})` in the same transaction. Until `E04` registers the `execute_split` handler, [worker.py](../../../../../../src/paysplit/worker.py) must only claim job types it has registered handlers for (`job_type IN (...)`) so `execute_split` rows remain `pending` rather than dead-lettering.

## Data schema and migrations

Migration `0004_salary_collection.py` revises `0003_ledger_core` and creates two tables owned by `collection_accounts` and `salary`.

### `collection_accounts`

| Column | Type & Constraints | Purpose |
| --- | --- | --- |
| `id` | `UUID` PK | Server-generated UUID |
| `user_id` | `UUID` FK -> `users.id` (`RESTRICT`), `UNIQUE`, `NOT NULL` | One dedicated Salary Collection Account per user |
| `ledger_account_id` | `UUID` FK -> `ledger_accounts.id` (`RESTRICT`), `UNIQUE`, `NOT NULL` | Backing `salary` ledger account |
| `provider` | `VARCHAR(32)` `NOT NULL` (default `"paystack"`) | Payment provider identifier |
| `provider_customer_id` | `VARCHAR(128)` `NULL` | Paystack customer code |
| `provider_account_id` | `VARCHAR(128)` `NULL` | Paystack dedicated account ID |
| `account_number` | `VARCHAR(32)` `NULL`, `UNIQUE` (partial `WHERE account_number IS NOT NULL`) | Virtual NUBAN for pay-in matching |
| `bank_name` | `VARCHAR(128)` `NULL` | Virtual account bank name |
| `account_name` | `VARCHAR(255)` `NULL` | Virtual account display name |
| `currency` | `VARCHAR(3)` `NOT NULL` (default `"NGN"`) | ISO currency |
| `status` | `VARCHAR(32)` `NOT NULL` (`pending \| active \| failed`) | Provisioning state machine |
| `last_error` | `TEXT` `NULL` | Sanitized last provider error for retry diagnostics |
| `created_at`, `updated_at` | `TIMESTAMPTZ` `NOT NULL` | `TimestampMixin` |

### `salary_payments`

| Column | Type & Constraints | Purpose |
| --- | --- | --- |
| `id` | `UUID` PK | Server-generated UUID |
| `user_id` | `UUID` FK -> `users.id` (`RESTRICT`), `NULL`, index | Null only when `status = 'unmatched'` |
| `collection_account_id` | `UUID` FK -> `collection_accounts.id` (`RESTRICT`), `NULL`, index | Matched virtual collection account |
| `ledger_transaction_id` | `UUID` FK -> `ledger_transactions.id` (`RESTRICT`), `NULL`, `UNIQUE` | Crediting ledger transaction |
| `provider` | `VARCHAR(32)` `NOT NULL` | Provider name (`paystack`) |
| `provider_reference` | `VARCHAR(255)` `NOT NULL`, `UNIQUE` | Idempotency key preventing duplicate pay-in credits (`INV-5`) |
| `account_number` | `VARCHAR(32)` `NOT NULL` | Target virtual NUBAN from webhook |
| `amount_kobo` | `BIGINT` `NOT NULL`, `CHECK (amount_kobo > 0)` | Integer minor units (`INV-1`) |
| `currency` | `VARCHAR(3)` `NOT NULL` (default `"NGN"`) | ISO currency |
| `status` | `VARCHAR(32)` `NOT NULL` (`credited \| unmatched`) | Reconciliation status (`E02-REQ-07`) |
| `paid_at` | `TIMESTAMPTZ` `NOT NULL` | Provider settlement timestamp |
| `raw_metadata` | `JSONB` `NOT NULL` (default `{}`) | Scrubbed provider metadata |
| `created_at`, `updated_at` | `TIMESTAMPTZ` `NOT NULL` | `TimestampMixin` |

**Rollback safety:** `0004_salary_collection.py` `downgrade()` drops `salary_payments` then `collection_accounts` cleanly with no impact on `0003_ledger_core`.

## Component and state flows

### 1. Virtual account provisioning (`AD-2` lock-free HTTP)

```mermaid
stateDiagram-v2
    [*] --> pending: POST /salary-account (TX1 creates salary LedgerAccount + pending row)
    pending --> active: Paystack DVA succeeds (TX2 saves NUBAN & bank_name)
    pending --> failed: Paystack DVA fails (TX2 saves last_error, returns 502)
    failed --> pending: Retry POST /salary-account (TX1 resets to pending)
    active --> active: Repeat POST /salary-account (returns 200 idempotently)
```

### 2. Signed pay-in webhook & concurrent replay flow

```mermaid
sequenceDiagram
    participant P as Paystack / simulate_pay_in
    participant W as POST /webhooks/payments
    participant DB as PostgreSQL (provider_events, salary_payments, ledger, jobs)

    P->>W: Raw JSON + X-Paystack-Signature
    W->>W: verify_webhook_signature(raw_body, sig)
    alt Invalid signature
        W-->>P: 401 INVALID_WEBHOOK_SIGNATURE
    end
    W->>DB: Savepoint INSERT provider_events(provider, event_key)
    alt Duplicate event_key (IntegrityError)
        W-->>P: 200 {status: "ok", duplicate: true}
    end
    W->>DB: Lookup collection_accounts by account_number
    alt Unknown account_number
        W->>DB: INSERT salary_payments(status="unmatched", user_id=NULL) + AuditLog
        W-->>P: 200 {status: "ok", outcome: "unmatched"}
    else Active collection account
        W->>DB: INSERT salary_payments(provider_reference, status="credited")
        W->>DB: plan_salary_pay_in() -> ledger.post_transaction()
        W->>DB: INSERT jobs(job_type="execute_split", idempotency_key="split:{id}")
        W->>DB: COMMIT
        W-->>P: 200 {status: "ok", outcome: "credited"}
    end
```

## Invariants and decisions

### AD-9 — Two-phase DVA provisioning with `assert_kyc_approved`
- **Binds:** E02
- **Prevents:** Holding PostgreSQL row locks across Paystack HTTP calls (`AD-2`) and abusing `assert_can_disburse` with synthetic `1`-kobo amounts (`INV-8`).
- **Rule:** `collection_accounts` must commit a `pending` row and `salary` `LedgerAccount` before calling `PaymentProvider.create_virtual_account()`, update to `active` or `failed` in a second transaction, and gate provisioning through `assert_kyc_approved(session, user, action="provision_collection_account")`.
- **Why:** Keeps DB connection pools unblocked during Paystack latency while preserving retryability on `failed` provisions and uniform `KYC_REQUIRED` responses.

### AD-10 — Plaintext virtual NUBAN display & `execute_split` outbox decoupling
- **Binds:** E02, E04
- **Prevents:** Blocking employer salary transfers with masked virtual account numbers, and dead-lettering `execute_split` jobs before `E04` ships.
- **Rule:** `collection_accounts` stores and returns the full Paystack virtual `account_number` for employer sharing, `salary` always enqueues `execute_split` on confirmed pay-in without querying `split_rules`, and `worker.py` claims only registered `job_type` values.
- **Why:** Decouples `E02` verification from `E03`/`E04` while keeping `salary_payments` + ledger credit + job enqueue atomic (`AD-4`).

## Spine impact and deferred

- **Spine impact:** Add `PAYSTACK_SECRET_KEY`, `PAYSTACK_WEBHOOK_SECRET`, `PAYSTACK_BASE_URL`, `PAYSTACK_TIMEOUT_SECONDS`, and `PAYSTACK_DVA_PREFERRED_BANK` to `Settings` in [config.py](../../../../../../src/paysplit/common/config.py). No parent `AD-n` amendments required; `PaymentProvider` port is already indexed in [arch-spine-paysplit.md](../../../arch-spine-paysplit/arch-spine-paysplit.md#contract-index).
- **Deferred to `bmad-build` (Story `2.2`):** Exact Pydantic schema field names/examples, Paystack test-mode `preferred_bank` fallback (`test-bank` vs `wema-bank`), and 5-thread concurrent webhook replay test harness.
- **Deferred to `E04`:** `execute_split` job handler and no-op handling when a user has zero active `split_rules`.
- **Deferred to `E06`:** Admin reconciliation resolution workflow for `salary_payments.status == "unmatched"` rows.

## Open questions

None blocking Story `2.2` build.
