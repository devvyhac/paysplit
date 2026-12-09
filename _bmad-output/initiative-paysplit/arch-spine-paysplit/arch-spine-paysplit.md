---
title: "PaySplit — Architecture Spine"
template: arch-spine
label: "Architecture Spine"
version: 1.0.0
category: delivery
status: final
created: "2026-12-07"
updated: "2026-12-08"
sources:
  - _bmad-output/initiative-paysplit/prd-paysplit/prd-paysplit.md
  - docs/PaySplit Backend Master Build Specification for AI Agents.md
---

# PaySplit — Architecture Spine

## Table of Contents

- [Context and inherited invariants](#context-and-inherited-invariants)
- [Coupling radar](#coupling-radar)
- [Design paradigm and boundaries](#design-paradigm-and-boundaries)
- [Invariants and decisions](#invariants-and-decisions)
- [Consistency conventions](#consistency-conventions)
- [Stack](#stack)
- [Structural seed and operations](#structural-seed-and-operations)
- [Contract index](#contract-index)
- [Capability map](#capability-map)
- [Explicitly deferred decisions](#explicitly-deferred-decisions)

## Context and inherited invariants

This Architecture Spine governs the PaySplit Backend API & Core Engine initiative, inheriting requirements and constraints from [prd-paysplit.md](../prd-paysplit/prd-paysplit.md) and [PaySplit Backend Master Build Specification for AI Agents.md](../../../docs/PaySplit%20Backend%20Master%20Build%20Specification%20for%20AI%20Agents.md).

**Inherited OKRs ([OKRs](../prd-paysplit/prd-paysplit.md#okrs)):**
- **OKR-1 — Ledger zero-sum & reconciliation:** Passable: 100% balanced (`SUM(entries) == 0`) with 0 negative balances; Good: 100% balanced + automated reconciliation job detects 0 mismatches.
- **OKR-2 — Zero duplicate splits/payouts:** Passable: 0 duplicates on sequential retries; Good: 0 duplicates under concurrent webhook/retry replay tests.
- **OKR-3 — Real sandbox E2E coverage:** Passable: 100% of P0 flows live on free-tier URL; Good: 100% of P0 + P1 flows live with demo & OpenAPI.
- **OKR-4 — Backend security & KYC gating:** Passable: 0 unauthenticated/unauthorized leaks and KYC gates all disbursements; Good: encrypted PII at rest, masked responses, provider webhook authentication, audit logs.
- **OKR-5 — API usability & documentation:** Passable: live OpenAPI spec + README + tool-choice writeup; Good: curated OpenAPI with error schemas/examples + Postman/curl collection.

**Inherited Invariants ([Invariants](../prd-paysplit/prd-paysplit.md#invariants)):**
`INV-1` (Integer money in kobo), `INV-2` (Double-entry balance), `INV-3` (Ledger-derived balances), `INV-4` (Non-negative balances under row locks), `INV-5` (Idempotent money events), `INV-6` (Uncertain is not failed — `processing`), `INV-7` (No state regression), `INV-8` (Backend KYC gating via `assert_can_disburse`), `INV-9` (Single non-deleted rule per destination), `INV-10` (Percentage base on original confirmed salary), `INV-11` (All-or-nothing rule execution / skip on insufficient funds), `INV-12` (Remainder retention in salary account), `INV-13` (Real sandbox integrations behind ports; pure core), `INV-14` (Secrets and PII encrypted at rest, masked in responses, omitted from logs).

**Shared Nouns ([Shared nouns and seams](../prd-paysplit/prd-paysplit.md#shared-nouns-and-seams)):**
`User`, `KYC Verification`, `Salary Collection Account`, `Wallet`, `Beneficiary`, `Split Rule`, `Salary Payment`, `Split Execution`, `Transfer`, `Ledger Transaction`.

## Coupling radar

Cross-cutting patterns extracted from the PRD epic map (`Saved for this epic`) and Master Build Spec:

- **Auth, ownership & KYC gate:** Rotating hashed refresh tokens + short-lived JWTs (`E01`), route-level `current_user` / `require_verified_email` / `require_admin` dependencies, and a single `assert_can_disburse(user, amount, kind)` gate enforced by every money-moving service (`E01`–`E06`).
- **Double-entry ledger & row-locking rail:** All money movements (`salary_payments`, `wallets`, `transfers`) post balanced `ledger_entries` and update `cached_balance` in one DB transaction under `SELECT ... FOR UPDATE` (`E02`–`E04`).
- **Provider ports & webhook intake:** Raw-body signature verification -> `provider_events` unique insert -> asynchronous job dispatch (`E01`, `E02`, `E04`, `E06`).
- **Postgres-backed job queue & outbox:** `jobs` table claimed with `FOR UPDATE SKIP LOCKED` by a worker process handles split execution, transfer verification sweeps, reconciliation, and transactional emails/notifications written in the same DB transaction as business state (`E02`, `E04`, `E05`).
- **Append-only audit & PII protection:** Field-level encryption (`BVN`, `NIN`, bank account numbers), masked response DTOs, and append-only `audit_logs` across auth, KYC, rules, splits, transfers, and admin actions (`E01`–`E06`).

## Design paradigm and boundaries

- **Paradigm:** Modular monolith, layered by feature (`router -> service -> data access`), paired with a pure-Python money core (`money`, `split_engine`, `ledger_rules`, `transfer_state`) that has zero FastAPI, SQLAlchemy, or provider SDK imports.
- **Module Boundaries:** `auth`, `users`, `kyc`, `collection_accounts`, `wallets`, `beneficiaries`, `rules`, `ledger`, `salary`, `splits`, `transfers`, `webhooks`, `notifications`, `statements`, `audit`, `admin`, `scheduler`, `common`.
- **Core Entity Ownership:** Each module owns writes to its tables (`ledger` owns `ledger_accounts`, `ledger_transactions`, `ledger_entries`; `splits` owns `split_executions`, `split_execution_items`; `transfers` owns `transfers`, `transfer_attempts`; `webhooks` owns `provider_events`). Cross-module mutations call the owning service within the caller's DB transaction.
- **Auth, Tenancy & Audit Backbone:** Single-tenant user-scoped ownership (`user_id == current_user.id`) on all customer queries; `role == "admin"` enforced via `require_admin` on `/admin/*`; append-only `audit_logs` written inside the same transaction as sensitive mutations.
- **Telemetry Hooks (OKR-1 – OKR-5):** Structured JSON logs with `request_id`, Sentry error capture, `/health/live` & `/health/ready`, `GET /admin/reconciliation` mismatch counters (`OKR-1`), `transfer_attempts` + `provider_events` dedupe logs (`OKR-2`), and curated `/openapi.json` (`OKR-5`).

```mermaid
flowchart TD
    Router["API Routers (FastAPI / Pydantic v2)"] --> Service["Feature Services (TX & Business Rules)"]
    Worker["Background Worker (FOR UPDATE SKIP LOCKED)"] --> Service
    Service --> Core["Pure Python Core (money, split_engine, ledger_rules, transfer_state)"]
    Service --> Data["Data Access (SQLAlchemy 2.0 Models / PostgreSQL)"]
    Service --> Ports["Provider Ports (VerificationProvider, PaymentProvider, EmailProvider)"]
    Ports --> Adapters["Sandbox Adapters (Didit, Flutterwave, Resend)"]
```

## Invariants and decisions

### AD-1 — Pure-Python money core behind provider ports
- **Binds:** all
- **Prevents:** Framework or vendor SDK coupling leaking into split math, ledger balancing, or transfer state transitions (`INV-1`, `INV-13`).
- **Rule:** `core/` (`money`, `split_engine`, `ledger_rules`, `transfer_state`) must have zero imports from FastAPI, SQLAlchemy, Pydantic, or provider SDKs, enforced by `mypy` and unit/property-based tests; external vendors sit behind `VerificationProvider`, `PaymentProvider`, and `EmailProvider` protocols.
- **Why:** Guarantees deterministic unit/property verification for `OKR-1` and isolates sandbox vendor quirks (`INV-13`). [ADOPTED]

### AD-2 — Sync SQLAlchemy 2.0 with lock-free external I/O
- **Binds:** all
- **Prevents:** Async session lifecycle bugs under row locking and database connection pool exhaustion during slow provider HTTP calls (`OKR-2`, `INV-4`).
- **Rule:** API endpoints and workers use synchronous SQLAlchemy 2.0 sessions (`psycopg` 3) executed in FastAPI's threadpool; services must never hold an open DB transaction or row lock while calling `PaymentProvider`, `VerificationProvider`, or `EmailProvider` over HTTP (`httpx`).
- **Why:** Explicit sync transactions with `SELECT ... FOR UPDATE` are simpler to reason about in a 3-day build, and committing `pending`/reserved state before HTTP calls prevents pool starvation.

### AD-3 — Row-locked double-entry ledger with atomic cache
- **Binds:** E02, E03, E04
- **Prevents:** Concurrent overdrafts, unbalanced postings, and stale cached balances (`OKR-1`, `INV-2`, `INV-3`, `INV-4`).
- **Rule:** Every money mutation locks debited `ledger_accounts` rows (`SELECT ... FOR UPDATE`), validates `SUM(signed_amount) == 0` and non-negative resulting balance for `salary`/`wallet` accounts, inserts immutable `ledger_entries` (DB trigger/privilege blocks `UPDATE`/`DELETE`), and updates `cached_balance` in the same DB transaction.
- **Why:** Satisfies `OKR-1` zero-sum and concurrency requirements against real PostgreSQL. [ADOPTED]

### AD-4 — DB-enforced idempotency and transactional outbox
- **Binds:** E02, E04, E05, E06
- **Prevents:** Duplicate salary credits, duplicate split executions, duplicate payouts, and lost notifications (`OKR-2`, `INV-5`).
- **Rule:** Uniqueness is enforced at PostgreSQL level (`provider_events(provider, event_key)`, `salary_payments(provider_reference)`, `split_executions(salary_payment_id)`, `transfers(reference)`, `ledger_transactions(idempotency_key)`); notification/email jobs are inserted into `jobs` in the same DB transaction as the business state change and claimed via `FOR UPDATE SKIP LOCKED`.
- **Why:** Eliminates Redis dependency on free-tier hosting while guaranteeing at-most-once money execution under concurrent retries (`OKR-2`). [ADOPTED]

### AD-5 — Uncertain transfers remain `processing` until verified
- **Binds:** E04
- **Prevents:** Double payouts caused by blind retries after provider timeouts or 5xx responses, and backward state regression (`OKR-2`, `INV-6`, `INV-7`).
- **Rule:** Services create `transfers` with a unique internal `reference` and reserve funds (`salary -> pending_payout`) before calling `PaymentProvider.transfer()`; timeouts/5xx keep status in `processing`, log a `timeout` row in `transfer_attempts`, and enqueue a `verify_transfer()` sweep job; terminal states (`success`, `failed`, `reversed`) reject all backward transitions.
- **Why:** Directly enforces `INV-6` and `INV-7` and achieves `OKR-2` stretch verification. [ADOPTED]

### AD-6 — Centralized backend KYC gate and encrypted PII
- **Binds:** all
- **Prevents:** Client-side bypass of KYC/tier limits and plaintext exposure of `BVN`, `NIN`, or bank account numbers (`OKR-4`, `INV-8`, `INV-14`).
- **Rule:** Every money-moving service calls `assert_can_disburse(user, amount, kind)` (verifying KYC `approved`, active account, and `transaction_limits`); `BVN`, `NIN`, and account numbers are encrypted at rest with `cryptography` (Fernet/AES-GCM), masked to last-4 in API responses, and scrubbed from logs; webhooks authenticate the provider before processing. Flutterwave v3 uses `verif-hash` and independent server-side verification of successful payments. Didit uses raw-body HMAC.
- **Why:** Meets `OKR-4` security and compliance criteria across all epics. [ADOPTED]

### AD-7 — In-memory per-instance rate limiting for v1
- **Binds:** E01
- **Prevents:** Unbounded credential stuffing or verification-email spam on public auth endpoints (`OKR-4`).
- **Rule:** Auth endpoints (`register`, `login`, `resend-verification`, `forgot-password`) enforce per-IP/per-account rate limits using an in-memory sliding-window/token-bucket limiter returning `429` with `Retry-After`, explicitly documented as per-instance in `README.md`.
- **Why:** Avoids extra DB writes or Redis on free-tier hosting within the 3-day window; upgradeable to Redis/Postgres in v2.

### AD-8 — Neon pooled runtime and adaptive worker polling
- **Binds:** E02, E04, E05
- **Prevents:** Exceeding Neon's 100 CU-hour/month free compute cap or exhausting direct connections (`OKR-3`).
- **Rule:** Runtime API and worker processes connect via Neon's `-pooler` (PgBouncer) URL while Alembic migrations use the direct connection URL; the `jobs` worker uses exponential idle backoff (e.g., 2s active -> up to 60s idle) and supports running either as a standalone process or an optional lifespan thread inside the Render Web Service.
- **Why:** Keeps free-tier Neon Postgres able to scale to zero during idle periods and fits Render's free Web Service deployment model.

## Consistency conventions

| Concern | Convention |
| --- | --- |
| Entity & table naming | Singular domain nouns in code (`Wallet`, `SplitRule`); plural `snake_case` table names (`wallets`, `split_rules`). |
| Primary keys | `UUID` (v4/v7) generated server-side on all tables. |
| Money & currency | `BIGINT` integer minor units (`kobo`) paired with explicit `currency` (`"NGN"`), never floats or `Decimal` in storage/arithmetic. |
| Timestamps | `TIMESTAMPTZ` UTC in DB; ISO 8601 UTC (`Z`) in JSON responses. |
| Error envelope | `{"error": {"code": "<UPPER_SNAKE>", "message": "<human>", "details": {...}, "request_id": "<uuid>"}}`. |
| Idempotency header | `Idempotency-Key` header required/supported on mutating money endpoints (`POST /splits/run-now`, `POST /wallets/{id}/move-to-salary`). |
| Pagination | Cursor or page-based with `limit` (default 20, max 100) and total/next metadata. |
| Auth & RBAC | Route dependencies `current_user`, `require_verified_email`, `require_admin`; Pydantic request models set `extra="forbid"`. |
| Logging & PII | Structured JSON logs with `request_id`; never log tokens, secrets, `BVN`, `NIN`, or full account numbers. |
| Configuration | Typed Pydantic `BaseSettings` loaded from env; fail fast at startup on missing required secrets/keys. |

## Stack

| Name | Version | Purpose |
| --- | --- | --- |
| Python | 3.12+ | Runtime language |
| FastAPI | 0.165.1 | REST API, dependency injection, OpenAPI generation |
| Pydantic | 2.14.4 | Request/response schemas (`extra="forbid"`), settings |
| SQLAlchemy | 2.1.10 | Sync ORM, explicit transactions, `SELECT ... FOR UPDATE` |
| psycopg | 3.3.9 | PostgreSQL driver (`psycopg[binary]`) |
| Alembic | 1.20.1 | Schema migrations |
| uv | 0.13.13 | Package and environment management |
| httpx | 0.29.0 | Provider HTTP client (Flutterwave, Didit) |
| argon2-cffi | 25.1.0 | Password hashing |
| PyJWT | 2.15.1 | Short-lived access JWTs |
| cryptography | 51.0.1 | Field-level PII encryption (`BVN`, `NIN`, account numbers) |
| resend | 2.56.3 | Transactional email adapter (`EmailProvider`) |
| pytest | 9.2.0 | Unit, property-based, and real-Postgres integration tests |
| ruff | 0.16.0 | Linting and formatting |
| mypy | 2.4.0 | Static type checking (strict on `core/`) |

**External Providers & Hosting (Free Tier):** Flutterwave (test mode) for virtual collection accounts & transfers; Didit (sandbox) for Nigeria BVN/NIN + liveness; Resend (free tier) for transactional email; Render (free Web Service) + Neon (free managed PostgreSQL, 1 GB storage / 100 CU-h/month); Sentry (free tier) for error tracking.

## Structural seed and operations

- **Deployment & Environments:** Local dev (`docker compose` Postgres + `uv run`), CI (GitHub Actions with Postgres service container running `ruff`, `mypy`, `pytest`), Production/Demo (Render Web Service + Neon PostgreSQL).
- **Operational Envelope:** Neon free tier (1 GB storage, 100 CU-hours/month, 5-min scale-to-zero) requires `-pooler` connection strings at runtime, direct URL for Alembic, and adaptive worker polling backoff (`AD-8`). Render free Web Service spins down after 15 min inactivity (documented cold-start behavior in `README.md`). Cost bound: \$0/month across all free-tier services and sandboxes (Render, Neon, Resend, Sentry, Flutterwave test mode, Didit sandbox).
- **Pre-ship Verification Gates:** (1) `pytest` suite against real PostgreSQL proving `OKR-1`/`OKR-2` (zero-sum, concurrent debits, concurrent webhook replay); (2) route-enumeration auth test proving `OKR-4` (no unprotected non-public routes, customer tokens rejected on `/admin/*`); (3) `ruff` + `mypy` clean on `core/`; (4) live E2E sandbox smoke test (`OKR-3`).

```text
paysplit/
├── alembic/                  # DB migrations
├── src/paysplit/
│   ├── core/                 # Pure Python: money, split_engine, ledger_rules, transfer_state
│   ├── common/               # Config, errors, pagination, security/crypto, logging, rate_limit
│   ├── adapters/             # VerificationProvider (Didit), PaymentProvider (Flutterwave), EmailProvider (Resend)
│   ├── modules/              # auth, users, kyc, collection_accounts, wallets, beneficiaries,
│   │                         # rules, ledger, salary, splits, transfers, webhooks, notifications,
│   │                         # statements, audit, admin, scheduler
│   ├── main.py               # FastAPI app factory & lifespan
│   └── worker.py             # Standalone / embeddable FOR UPDATE SKIP LOCKED job runner
└── tests/                    # unit/, integration/ (real Postgres), e2e/
```

```mermaid
erDiagram
    users ||--|| user_profiles : has
    users ||--o{ kyc_verifications : submits
    users ||--o| collection_accounts : owns
    users ||--o{ wallets : owns
    users ||--o{ beneficiaries : defines
    users ||--o{ split_rules : configures
    users ||--o{ ledger_accounts : owns
    wallets ||--|| ledger_accounts : backed_by
    collection_accounts ||--|| ledger_accounts : backed_by
    wallets ||--o| split_rules : target_of
    beneficiaries ||--o| split_rules : target_of
    collection_accounts ||--o{ salary_payments : receives
    salary_payments ||--o| split_executions : triggers
    split_executions ||--|{ split_execution_items : contains
    split_execution_items ||--o| transfers : dispatches
    transfers ||--o{ transfer_attempts : logs
    ledger_transactions ||--|{ ledger_entries : contains
    ledger_accounts ||--o{ ledger_entries : records
```

## Contract index

| Contract | Status | Owning epic | Canonical path |
| --- | --- | --- | --- |
| Public REST OpenAPI Spec | Planned | E01–E06 | `openapi.json` (generated & curated at repo root) |
| `VerificationProvider` Port | Planned | E01 | `src/paysplit/adapters/verification/port.py` |
| `PaymentProvider` Port | Planned | E02 | `src/paysplit/adapters/payment/port.py` |
| `EmailProvider` Port | Planned | E05 | `src/paysplit/adapters/email/port.py` |
| Split Execution & Disbursements | Final | E04 | [API, jobs, transfer and reconciliation contract](../tickets/epic-split-execution-disbursements/arch-epic-split-execution-disbursements/contract.yaml) |
| Epic Tech Designs (`arch-epic`) | Deferred to epics | E01–E06 | `_bmad-output/initiative-paysplit/tickets/epic-*/arch-epic-*/` |

## Capability map

| PRD Epic | Master Spec Epics | Owning Modules | Governing ADs |
| --- | --- | --- | --- |
| **E01** — Identity, Onboarding & KYC Gating | E0, E1, E2, E12 | `auth`, `users`, `kyc`, `audit`, `common` | `AD-1`, `AD-2`, `AD-6`, `AD-7` |
| **E02** — Salary Collection & Ledger Core | E3, E5 | `collection_accounts`, `ledger`, `salary`, `webhooks` | `AD-1`, `AD-2`, `AD-3`, `AD-4`, `AD-8` |
| **E03** — Wallets, Beneficiaries & Split Rules | E4 | `wallets`, `beneficiaries`, `rules` | `AD-2`, `AD-3`, `AD-6` |
| **E04** — Split Execution & Disbursements | E6, E7, E11 | `splits`, `transfers`, `scheduler`, `webhooks` | `AD-1`, `AD-2`, `AD-3`, `AD-4`, `AD-5`, `AD-8` |
| **E05** — Visibility, Statements & Notifications | E8, E9 | `statements`, `notifications`, `ledger`, `salary` | `AD-2`, `AD-4`, `AD-6`, `AD-8` |
| **E06** — Admin Portal & Test Pay-Ins | E10, E13 | `admin`, `audit`, `salary` | `AD-2`, `AD-4`, `AD-6` |

## Explicitly deferred decisions

| Deferred item | Owning epic | Trigger to revisit |
| --- | --- | --- |
| Exact SQLAlchemy table columns, indexes, and Alembic migration scripts | E01–E06 (`arch-epic`) | At each epic's technical design / build |
| Exact Pydantic request/response schemas and OpenAPI examples | E01–E06 (`arch-epic`) | At each epic's technical design / build |
| Exact Didit BVN/NIN database-validation / liveness flow and Flutterwave `simulate_pay_in()` mechanism (`OQ-1`, `OQ-3`) | E01, E02 | Switched from Dojah (24h review window) to Didit (immediate sandbox) on 2026-12-08 |
| Wallet-to-salary internal movement endpoint (`OQ-2`, P1) | E03 / E04 | After verifying Flutterwave virtual account operating rules |
| Exact `transaction_limits` kobo caps per tier (`OQ-4`) | E01 / E04 | Before seeding `transaction_limits` |
| P2 stretch items: PDF statements/receipts (`OQ-5`), TOTP MFA, international KYC adapter, wallet target progress | E01, E03, E05 | Only if P0 + P1 complete with time remaining |
