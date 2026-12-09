---
title: "PaySplit — Backend API & Core Engine"
template: prd
label: "Initiative PRD"
version: 1.5.0
status: final
created: "2026-12-07"
updated: "2026-12-07"
sources:
  - docs/PaySplit_PRD.md
  - docs/PaySplit_Project_Scope.md
  - docs/PaySplit_Role_Backend.md
  - docs/PaySplit Backend Master Build Specification for AI Agents.md
---

# PaySplit — Backend API & Core Engine

## Table of Contents

- [Problem and users](#problem-and-users)
- [Scope and non-goals](#scope-and-non-goals)
- [OKRs](#okrs)
- [Invariants](#invariants)
- [Shared nouns and seams](#shared-nouns-and-seams)
- [Journeys](#journeys)
- [Capabilities Matrix](#capabilities-matrix)
- [Epic map](#epic-map)
- [Deferred decisions and risks](#deferred-decisions-and-risks)

## Problem and users

This Initiative PRD adapts [PaySplit_PRD.md](../../../docs/PaySplit_PRD.md), [PaySplit_Project_Scope.md](../../../docs/PaySplit_Project_Scope.md), and [PaySplit_Role_Backend.md](../../../docs/PaySplit_Role_Backend.md) for the 3-day Backend Engineer deliverable (API and core engine only; no UI).

Salaried employees receive income into one account and manually distribute money across savings, rent, bills, and family support. Manual splitting causes inconsistent saving, missed obligations, and poor visibility into whether transfers succeeded, failed, or are still pending. PaySplit solves this by provisioning a dedicated virtual **Salary Collection Account** per verified user and automatically routing confirmed salary in priority order into internal **Wallets** and external **Beneficiaries**, backed by an immutable double-entry ledger.

- **Salaried Employees (Customers):** Configure Wallets, Beneficiaries, and priority split rules; rely on automatic and manual (`Run Now`) salary splitting with accurate balances, receipts, and statements.
- **Authorized Administrators:** Inspect users, KYC states, salary payments, and split executions; trigger sandbox test salary pay-ins against verified accounts.
- **API Consumers (Client Teams & Assessors):** Separate web, mobile, and admin clients integrating via the documented OpenAPI contract.

## Scope and non-goals

**In now (3-day Backend Deliverable):**
- **P0 (Must have):** Auth & rotating sessions, email verification, password reset; Nigeria KYC (BVN or NIN + liveness) with backend eligibility gating and tiered limits; dedicated virtual **Salary Collection Account** provisioning and pay-in webhook; immutable double-entry **Ledger**; **Wallets**, **Beneficiaries**, and **Split Rules** CRUD; deterministic **Split Engine** with automatic and manual `Run Now` execution; idempotent **Beneficiary** transfers and webhook reconciliation; execution history, transaction history, balances, and receipts; audit log, rate limiting, health checks, OpenAPI spec, automated tests, live free-tier deployment, README, and tool-choice writeup.
- **P1 (Should have):** Expected salary date (`1–31`) and next-split projection; Wallet-to-salary movement (only if provider-supported); CSV statements; in-app notifications and mandatory transactional emails; Admin API endpoints (overview, users, salary transactions, admin-initiated test pay-in); reconciliation job; user data export; structured logging and error tracking.

**Later (with trigger):**
- **P2 stretch items** (PDF statements and receipts, Wallet target progress tracking, notification preferences, monthly summary email, MFA, security-alert emails) — *trigger: only if P0 and P1 complete with time remaining in the 3-day window*.
- International KYC and non-NGN payment rail adapters — *trigger: expanding beyond Nigeria launch* (keep `VerificationProvider` interface ready).
- Web, mobile, and admin UIs — *trigger: separate frontend/mobile/design roles building against the OpenAPI contract*.

**Never (Out of scope for v1):**
- Linking existing personal bank accounts as an alternative salary funding method or debiting external user bank accounts.
- Non-salary incoming payment types, manual external funding of Wallets, or direct external withdrawals from Wallets.
- Sender-specific or minimum-incoming-amount split conditions, or weekly/arbitrary split schedules.
- Automatic sweeping of unallocated salary remainder into a Wallet or Beneficiary.
- Investment, lending, credit products, or any frontend/mobile UI code.

## OKRs

**Objective 1 — Prove money correctness and zero-duplication reliability under real sandbox execution.**

| ID | Key Result | Baseline | Passable (Floor) | Good (Target) | Excellent (Stretch) | Measurement & Window | Epics |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **OKR-1** | Ledger zero-sum & balance reconciliation accuracy across all test and sandbox runs | Greenfield | 100% balanced (`SUM(entries) == 0`) with 0 negative balances | 100% balanced + automated reconciliation job detects 0 mismatches | 100% balanced + property-based tests & concurrent stress tests pass | `pytest` + reconciliation job at submission | E02, E04 |
| **OKR-2** | Duplicate salary splits or duplicate beneficiary payouts on webhook/retry replay | Greenfield | 0 duplicate splits or payouts on sequential retries | 0 duplicates under concurrent webhook/retry replay tests | 0 duplicates + verified `verify_transfer()` recovery from ambiguous timeouts | Integration & concurrency tests at submission | E02, E04 |
| **OKR-3** | P0 + P1 backend capabilities working end-to-end against real sandboxes (no mocks) | Greenfield | 100% of P0 flows live on free-tier URL | 100% of P0 + P1 flows live with demo & OpenAPI | P0 + P1 + P2 stretch items live with full observability | Live URL + 3–5 min demo at submission | E01–E06 |

**Objective 2 — Deliver a secure, judge-ready API that client teams and human assessors can verify and interview on.**

| ID | Key Result | Baseline | Passable (Floor) | Good (Target) | Excellent (Stretch) | Measurement & Window | Epics |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **OKR-4** | Backend security & KYC gating enforcement | Greenfield | 0 unauthenticated/unauthorized leaks; KYC gates all disbursements | Encrypted PII at rest, masked responses, raw-body webhook sigs, audit logs | Rate limiting + `mypy` core clean + zero high-severity findings | Automated security tests + code review at submission | E01–E06 |
| **OKR-5** | API usability & assessment documentation completeness | Greenfield | Live OpenAPI spec + README + tool-choice writeup | Curated OpenAPI with error schemas/examples + Postman/curl collection | Frontend/mobile team can integrate without asking clarifying questions | Judge review & post-submission interview | E01–E06 |

**Counter-Metrics (keeping the key results honest):**
- **Test realism (guards OKR-1, OKR-2, OKR-3):** Core money & concurrency tests run against a real PostgreSQL instance (not SQLite/mocks) and sandboxes use real provider test APIs.
- **Interview defensibility (guards OKR-5):** Every architectural choice and trade-off in the tool-choice writeup is backed by working code in the repo.

## Invariants

- **INV-1 — Integer money:** PaySplit shall store and calculate all monetary amounts as integer minor units (`kobo`) with an explicit `currency` (`NGN`), never floating-point numbers.
- **INV-2 — Double-entry balance:** PaySplit shall record every financial movement as a balanced double-entry ledger transaction whose immutable entries sum to `0`.
- **INV-3 — Ledger-derived balances:** PaySplit shall derive every **Salary Collection Account** and **Wallet** balance from ledger entries, updating any cached balance atomically within the same database transaction.
- **INV-4 — Non-negative balances:** IF a debit would reduce a **Salary Collection Account** or **Wallet** balance below `0`, THEN PaySplit shall reject the transaction under row-level locking.
- **INV-5 — Idempotent money events:** PaySplit shall enforce unique idempotency keys on provider events, salary payments, split executions, and external transfers.
- **INV-6 — Uncertain is not failed:** IF a transfer times out or returns an ambiguous response, THEN PaySplit shall hold it in `processing` until reconciled.
- **INV-7 — No state regression:** IF a transaction or transfer reaches a finalized state (`success`, `failed`, `reversed`), THEN PaySplit shall reject any transition backward to a non-final state.
- **INV-8 — Backend KYC gating:** WHILE a user's KYC status is not `approved`, PaySplit shall block rule activation, split execution, external transfers, and Wallet-to-salary movements on the backend.
- **INV-9 — Single rule per destination:** PaySplit shall permit at most one non-deleted **Split Rule** per **Wallet** or **Beneficiary**.
- **INV-10 — Percentage base:** PaySplit shall calculate every percentage **Split Rule** against the original confirmed salary amount (`floor(base * basis_points / 10000)`), never against the shrinking remainder.
- **INV-11 — All-or-nothing rule execution:** IF remaining available salary is less than a rule's requested amount, THEN PaySplit shall record that rule as `skipped` (`insufficient_funds`) and continue evaluating lower-priority rules.
- **INV-12 — Remainder retention:** PaySplit shall retain any unallocated salary remainder in the user's **Salary Collection Account**.
- **INV-13 — Real sandbox integrations:** PaySplit shall integrate real provider sandboxes behind vendor-agnostic ports while keeping the core split engine and ledger free of provider SDK imports.
- **INV-14 — Secrets and PII protection:** PaySplit shall encrypt sensitive identifiers (`BVN`, `NIN`, account numbers) at rest, mask them in API responses, and omit secrets and PII from logs.

## Shared nouns and seams

| Noun | Definition | Major States | System of Record |
| --- | --- | --- | --- |
| **User** | Registered customer or seeded administrator | `unverified`, `active`, `restricted` | PaySplit DB (`users`) |
| **KYC Verification** | Identity + liveness check for a user | `not_started`, `in_progress`, `pending_review`, `action_required`, `approved`, `rejected`, `reverification_required` | PaySplit DB + KYC Provider |
| **Salary Collection Account** | Dedicated virtual bank account receiving salary | `pending`, `active`, `failed` | PaySplit DB + Payment Provider |
| **Wallet** | Internal purpose-based savings ledger account | `active`, `archived` | PaySplit DB (`wallets`, `ledger_accounts`) |
| **Beneficiary** | External bank recipient for payouts | `active`, `removed` | PaySplit DB (`beneficiaries`) |
| **Split Rule** | Priority-ordered fixed or percentage instruction (`1–10`) | `draft`, `active`, `paused`, `deleted` | PaySplit DB (`split_rules`) |
| **Salary Payment** | Confirmed incoming credit to collection account | `received`, `confirmed`, `awaiting_split`, `split_in_progress`, `split_complete` | PaySplit DB (`salary_payments`) |
| **Split Execution** | One automatic or manual run against a salary payment | `pending`, `successful`, `partially_completed`, `failed` | PaySplit DB (`split_executions`) |
| **Transfer** | External beneficiary payout or internal wallet return | `pending`, `processing`, `success`, `failed`, `reversed` | PaySplit DB (`transfers`) + Payment Provider |
| **Ledger Transaction** | Balanced, immutable group of debit/credit entries | `posted` (append-only; reversals append counter-entries) | PaySplit DB (`ledger_transactions`) |

**External Seams:**
- **KYC Provider Port (`VerificationProvider`, Nigeria adapter e.g. Dojah):** Identity verification (`BVN`/`NIN`), liveness, status polling, signed webhooks.
- **Payment Provider Port (`PaymentProvider`, e.g. Flutterwave test mode):** Virtual collection account provisioning, bank list/account resolution, pay-in webhooks, external transfers, transfer verification, sandbox pay-in simulation.
- **Email Provider Port (`EmailProvider`, e.g. Resend/Brevo/Mailtrap):** Transactional emails (verification, KYC result, salary received, disbursement receipts, failure alerts).

```mermaid
flowchart LR
    Clients["Web / Mobile / Admin API Consumers"] -->|"REST JSON + JWT"| API["PaySplit Core API & Ledger"]
    API -->|"VerificationProvider"| KYC["Nigeria KYC Sandbox (Dojah)"]
    KYC -->|"Signed KYC Webhooks"| API
    API -->|"PaymentProvider"| Pay["Payment Sandbox (Flutterwave)"]
    Pay -->|"Signed Pay-In / Transfer Webhooks"| API
    API -->|"EmailProvider"| Email["Transactional Email Sandbox"]
```

## Journeys

- **UJ-1 — Onboarding & KYC Unlock:** Customer registers and verifies email (E01) -> completes country/phone setup and Nigeria BVN/NIN + liveness check (E01) -> backend marks KYC `approved` and unlocks financial actions (E01) -> provisions dedicated **Salary Collection Account** (E02).
- **UJ-2 — Destination & Rule Configuration:** Customer creates **Wallets** and **Beneficiaries** (E03) -> attaches at most one priority-ordered fixed or percentage **Split Rule** per destination and activates rules once KYC-approved (E03).
- **UJ-3 — Automatic & Manual Salary Split:** Employer (or admin test pay-in in E06) credits **Salary Collection Account** -> webhook confirms pay-in and posts ledger credit (E02) -> automatic split (or manual `Run Now` after preview) evaluates active rules in priority order, posts wallet allocations, and dispatches idempotent beneficiary transfers (E04) -> unallocated remainder stays in salary account (E04).
- **UJ-4 — Visibility, Reconciliation & Statements:** Customer queries balances, split history, transaction details, receipts, and CSV statements (PDF if P2 reached), and receives in-app/email alerts (E05); Admin inspects users, transactions, reconciliation, and triggers sandbox pay-ins (E06).

## Capabilities Matrix

| ID | Capability | Owning Epics | OKRs Moved |
| --- | --- | --- | --- |
| **CAP-1** | Identity, Auth, Nigeria KYC & Backend Eligibility Gating | E01 | OKR-3, OKR-4, OKR-5 |
| **CAP-2** | Virtual Salary Collection Account & Double-Entry Ledger Core | E02 | OKR-1, OKR-2, OKR-3, OKR-4 |
| **CAP-3** | Wallets, Beneficiaries & Priority Split Rules Management | E03 | OKR-3, OKR-4, OKR-5 |
| **CAP-4** | Deterministic Split Execution, Idempotent Transfers & Reconciliation | E04 | OKR-1, OKR-2, OKR-3, OKR-4 |
| **CAP-5** | Balances, Transaction History, Receipts, Statements & Notifications | E05 | OKR-3, OKR-5 |
| **CAP-6** | Admin Inspection API & Sandbox Test Pay-In Flow | E06 | OKR-3, OKR-4, OKR-5 |

## Epic map

**Start first:** **E01 (Identity, Onboarding & KYC Gating)** — establishes auth, ownership, and the backend KYC gate (`assert_can_disburse`) required by every downstream money epic.

### E01: Identity, Onboarding & KYC Gating
- **Owns:** CAP-1
- **Delivers:** Registration, email verification, rotating JWT auth, password reset, country/phone profile, Nigeria KYC (`BVN`/`NIN` + liveness) behind `VerificationProvider`, and backend `assert_can_disburse` gating with tiered limits for API consumers.
- **Outcome check:** Unverified users can manage drafts but are blocked from financial actions at the API layer; KYC-approved users pass eligibility checks.
- **OKRs moved:** OKR-3, OKR-4, OKR-5
- **Needs:** None (foundation epic).
- **Saved for this epic:**
  - Email/password registration, rate-limited email verification, password reset, and rotating hashed refresh tokens.
  - Country + phone profile setup; Nigeria `BVN` or `NIN` + liveness check; normalized KYC status machine (`not_started` through `reverification_required`).
  - Field-level encryption for `BVN`/`NIN` and masked API responses; audit logging on auth and KYC events.

### E02: Salary Collection & Ledger Core
- **Owns:** CAP-2
- **Delivers:** Dedicated virtual **Salary Collection Account** provisioning, signed pay-in webhook ingestion, **Salary Payment** confirmation, and the immutable double-entry **Ledger** (`Money`, `ledger_rules`, row-locked postings).
- **Outcome check:** Confirmed sandbox pay-ins post balanced double-entry credits once per `provider_reference` and derive exact kobo balances.
- **OKRs moved:** *TBD*
- **Needs:** E01 (verified user eligibility).
- **Saved for this epic:**
  - Provision virtual account post-KYC; expose account details and provisioning status (`pending`, `active`, `failed`).
  - Raw-body webhook signature verification and `provider_events` deduplication before enqueueing processing.
  - Double-entry ledger accounts (`external`, `salary`, `wallet`, `pending_payout`, `fees`) with immutable `ledger_entries`.

### E03: Wallets, Beneficiaries & Split Rules
- **Owns:** CAP-3
- **Delivers:** CRUD APIs for purpose-based **Wallets** (with optional targets), external **Beneficiaries** (with bank list and account-name resolution), and priority-ordered (`1–10`) fixed/percentage **Split Rules** (max 1 per destination).
- **Outcome check:** Users can configure, pause, resume, and delete destinations and rules while preserving historical records and enforcing the 1-rule-per-destination constraint.
- **OKRs moved:** *TBD*
- **Needs:** E01 (auth/ownership), E02 (wallet ledger accounts).
- **Saved for this epic:**
  - Wallet categories, optional non-locking target amount, block silent deletion if balance > 0 or pending tx exists; P1 Wallet-to-salary movement endpoint if provider-supported.
  - Beneficiary bank/account resolution, encrypted account numbers, masked display, preserve history on removal.
  - Rule states (`draft`, `active`, `paused`, `deleted`), `basis_points` for percentages, tie-breaker by earlier `created_at`.

### E04: Split Execution & Disbursements
- **Owns:** CAP-4
- **Delivers:** Pure deterministic **Split Engine**, automatic split execution on confirmed salary, manual `Run Now` (with preview), idempotent external **Transfer** state machine (`pending -> processing -> success | failed | reversed`), webhook/polling reconciliation, and Postgres-backed job worker.
- **Outcome check:** A confirmed salary splits once in priority order without exceeding available funds, allocates wallets atomically, never double-pays a beneficiary on retry, and reconciles ambiguous transfers.
- **OKRs moved:** *TBD*
- **Needs:** E02 (ledger & salary payments), E03 (active rules & destinations).
- **Saved for this epic:**
  - Property-based tests proving `sum(allocations) + remaining == available_amount` and integer floor rounding.
  - `split_execution_items` snapshots of rule/destination at execution time; `skipped` (`insufficient_funds`) handling without partial fulfillment.
  - Transfer attempt logging, `verify_transfer()` polling for stuck `processing` transfers, and reversal counter-entries on failure.

### E05: Visibility, Statements & Notifications
- **Owns:** CAP-5
- **Delivers:** Dashboard/balances summary API, paginated/filterable transaction and split-execution history APIs, downloadable receipts, CSV (P1) / PDF (P2) statements, user data export, and in-app + transactional email notifications.
- **Outcome check:** Every ledger movement, receipt, and statement total reconciles with the underlying ledger, and key lifecycle events trigger non-duplicate notifications.
- **OKRs moved:** *TBD*
- **Needs:** E02 (ledger), E04 (executions & transfers).
- **Saved for this epic:**
  - Dashboard endpoint separating salary received, allocated, wallet balances, remaining salary, and expected salary date (`1–31`, month-end fallback).
  - Mandatory transactional emails: welcome/verify, KYC result, salary received, disbursement receipt, failed transfer alert; monthly summary (P2).
  - Transaction detail endpoint without showing uncertain `processing` states as definitive failures.

### E06: Admin Portal & Test Pay-Ins
- **Owns:** CAP-6
- **Delivers:** Role-gated `/admin/*` API endpoints for platform overview metrics, user/KYC/transaction inspection, reconciliation reports, audit logs, and admin-initiated sandbox test salary pay-ins.
- **Outcome check:** Seeded admins can inspect platform state and trigger a test pay-in for a verified user that exercises the real incoming-salary webhook and split pipeline.
- **OKRs moved:** *TBD*
- **Needs:** E01 (admin RBAC), E02 (pay-in pipeline), E04 (split execution).
- **Saved for this epic:**
  - Admin accounts created via seed script/CLI only (never public registration); customer tokens rejected on `/admin/*`.
  - Admin test pay-in restricted to KYC-approved users with active collection accounts; recorded in `admin_pay_in_runs` and isolated from live metrics.

## Deferred decisions and risks

| ID | Decision / Question | Owner | Needed By |
| --- | --- | --- | --- |
| **OQ-1** | Confirm exact sandbox providers (e.g., Flutterwave + Dojah + Resend/Mailtrap) and free-tier host (Render/Railway/Neon/Supabase) | Backend Engineer | Before E01/E02 implementation |
| **OQ-2** | Confirm whether chosen payment sandbox supports Wallet-to-salary internal movement (P1) | Backend Engineer | Before E03/E04 |
| **OQ-3** | Confirm equal-priority rule tie-breaker (`created_at` ascending) | Product / Backend | Before E04 |
| **OQ-4** | Confirm tiered `transaction_limits` caps (per-transfer, daily, monthly in kobo) | Product / Backend | Before E01/E04 |
| **OQ-5** | Confirm whether PDF statements/receipts (P2) are in scope for the 3-day timebox | Backend Engineer | Before E05 |

**Initiative Risks:**
- **3-day timebox vs. scope breadth:** Mitigated by strict P0 -> P1 -> P2 tiering and cutting P2 items (PDFs, MFA, international KYC adapter) first.
- **Sandbox provider quirks or downtime:** Mitigated by ports/adapters isolation and early sandbox account verification.
- **Concurrency / duplicate webhooks:** Mitigated by PostgreSQL row locks (`SELECT ... FOR UPDATE`), `FOR UPDATE SKIP LOCKED` jobs, and DB unique constraints.
