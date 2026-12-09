---
title: 'Idempotent beneficiary transfers, timeout recovery, settlement & wallet-to-salary'
type: feature
ticket: '2'
created: '2026-12-09'
status: in-progress
baseline_revision: '0ed34df881cd2c93f446446a7ea911fe795d0f07'
route: full
route_source: auto
risk: high
review: ''
review_source: ''
lenses_ran: []
review_loop_iteration: 0
context:
  - _bmad-output/initiative-paysplit/tickets/epic-split-execution-disbursements/epic-split-execution-disbursements.md
  - _bmad-output/initiative-paysplit/tickets/epic-split-execution-disbursements/arch-epic-split-execution-disbursements/arch-epic-split-execution-disbursements.md
  - _bmad-output/initiative-paysplit/tickets/epic-split-execution-disbursements/arch-epic-split-execution-disbursements/contract.yaml
  - _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md
  - docs/PaySplit Backend Master Build Specification for AI Agents.md
  - _bmad-output/epic-frontend-backend-integration/epic-frontend-backend-integration.md
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Traces:** E04-REQ-04, E04-REQ-05, E04-REQ-06, E04-REQ-07, E04-REQ-09, INV-2, INV-3, INV-4, INV-5, INV-6, INV-7, INV-8, INV-13, OKR-1, OKR-2, OKR-3, OKR-4

**Problem:** 4.1 leaves positive beneficiary allocations deferred because there is no durable reservation, payout lifecycle, or outcome recovery. Retrying uncertain dispatch without a committed reservation and stable identity can double-pay or make ledger balances disagree with provider outcomes.

**Approach:** Add an isolated, deterministic payout simulator behind the provider port and a PostgreSQL-backed transfer lifecycle that reserves funds with execution, dispatches after commit, verifies uncertain outcomes by stable reference, applies idempotent settlement/release/reversal postings, and refreshes execution status. Add the optional idempotent wallet-to-salary internal movement. Exercise success, failure, timeout, delayed confirmation, and replay. Real gateway transfer calls remain deferred.

## Boundaries & Constraints

**Always:** INV-2 balanced immutable postings; INV-3 ledger-derived balances and atomic cache; INV-4 nonnegative balances under row locks; INV-5 database-enforced idempotency; INV-6 uncertain outcomes remain processing with reserve held; INV-7 terminal states never regress except verified success reversal; INV-8 backend KYC and tier gates; INV-13 provider isolation. Enforce Winston's separate simulator/verified-funds databases, roles, queues, accounts, credentials, and provenance checks. Count outstanding reserves across Lagos day/month windows, atomically replace reserve usage on success, release it on definitive failure, and retain gross settled usage after reversal.

**Never:** Call a real payout gateway or let simulator mode use real payout credentials; trust client/job payload for ownership, amount, or funding provenance; hold DB locks during provider calls; infer failure from timeout/age; directly edit ledger entries; implement 4.3 periodic sweeps/reconciliation findings.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| E04-REQ-04, INV-2, INV-5 | Reserve and dispatch | Positive beneficiary item in eligible simulated-funds execution | One transfer/reference and balanced salary-to-pending-payout reserve commit atomically; durable dispatch follows commit | Roll back execution and postings together on failure |
| E04-REQ-05, INV-6 | Timeout then recovery | Provider simulator times out after accepting; verification later reports success | Transfer stays processing with reserve; recovery applies one settlement and one payout | Never blind-resubmit; unknown remains processing |
| E04-REQ-06, INV-7 | Failure, success, reversal | Deterministic outcome, duplicate/out-of-order event, or verified post-success reversal | One release/settlement/reversal posting; execution status is recomputed; replay is a no-op | Reject identity mismatch and illegal transition for reconciliation |
| INV-3, INV-4, OKR-1 | Reservation accounting | Competing reservations, settlement, failure, Lagos window boundary | Tier admission counts reserves once; cache equals ledger sums; no salary/wallet negative | Reject whole execution on cap or balance violation |
| INV-13, OKR-3 | Simulator isolation | Simulated or unknown provenance presented to each DB mode | Simulator mode performs mock payouts only; verified-funds mode rejects non-provider-verified input; no real payout call | Fail closed on mode/provenance mismatch |
| E04-REQ-09, OKR-2 | Replay | Repeated execution, dispatch, verification, callback | At most one transfer and one successful payout per execution item | Stable unique constraints and ledger idempotency make repeats no-ops |
| E04-REQ-07, INV-4, INV-5, INV-8 | Wallet-to-salary | Verified user repeats or races a keyed wallet movement | One internal wallet-to-salary posting, gated by balance, KYC, and tier | Reject insufficient funds; duplicate key returns original result |

</frozen-after-approval>

## Code Map

- `src/paysplit/modules/splits/service.py::execute_split` -- current beneficiary-positive guard; extend its locked execution transaction to reserve transfers and create dispatch jobs alongside wallet postings.
- `src/paysplit/modules/splits/models.py`, `alembic/versions/0009_split_execution.py` -- execution/item tables; add additive transfer schema and links in a new migration.
- `src/paysplit/modules/ledger/service.py::post_plan` and `src/paysplit/core/ledger_rules.py` -- balanced, locked/idempotent reserve, settle, release, and post-success reversal postings; reuse caller-owned transaction.
- `src/paysplit/adapters/payment/port.py`, `simulator.py`, `src/paysplit/worker.py` -- vendor-neutral transfer/verification calls and durable job dispatch; keep mock outcomes deterministic and no network access.
- `src/paysplit/modules/kyc/service.py::assert_can_disburse` and split `_usage` -- existing gate and wallet-only accounting; extend usage with outstanding transfer reserves and gross successful settlements.
- `src/paysplit/modules/webhooks/{models,router,service}.py` -- existing event persistence/auth patterns for deduplicated transfer outcomes; use same outcome applicator as verification.
- `tests/conftest.py`, `tests/fakes.py`, `tests/integration/test_split_execution.py`, `tests/integration/test_ledger_core.py` -- PostgreSQL fixtures, provider doubles, and ledger/split tests; isolate funding mode in disposable databases.
- `src/paysplit/common/config.py`, `src/paysplit/main.py` -- startup settings and provider wiring; bind application mode to database-side mode and prevent simulator credentials from enabling real payouts.

## Tasks & Acceptance

**Execution:**
- [x] Add transfer, attempt, reservation/outcome link schema and migration with uniqueness, provenance, status, and safe routing snapshot constraints.
- [x] Extend provider port and local simulator with deterministic success, definitive failure, timeout-after-accept, delayed confirmation, verify, and replay behavior; do not add real payout implementation.
- [x] Extend split commitment and worker dispatch to reserve each beneficiary allocation atomically with execution and queue post-commit dispatch.
- [x] Implement shared locked outcome application for verification/events, settlement, release, post-success reversal, item/execution status, and tier usage accounting.
- [x] Add verified-email, user-scoped `POST /api/v1/wallets/{id}/move-to-salary` with `Idempotency-Key`, current KYC/tier gates, locked balance check, and an internal ledger posting without provider dispatch.
- [ ] Enforce simulator/verified-funds DB isolation and mode/provenance checks; prove no simulated call reaches real payout credentials or network.
- [ ] Enforce simulator/verified-funds DB isolation across database roles, queues, accounts, and credentials; prove no simulated call reaches a real payout and verify database mode/provenance checks.
- [x] Add PostgreSQL concurrency and recovery test cases for one payout maximum, balanced entries/caches, no negative user balances, tier reserve accounting, and duplicate/out-of-order events. Execution remains pending a disposable local PostgreSQL database.
- [x] Record UI/API/auth/status/error/browser acceptance in the build plan and create/link the frontend follow-up per repository instructions.

**Acceptance Criteria:**
- E04-REQ-04 / INV-2 / INV-5: WHEN an eligible split contains a beneficiary allocation, the system shall commit one stable transfer identity and balanced reserve with the execution before any payout call.
- E04-REQ-05 / INV-6 / OKR-2: WHEN dispatch times out after simulated provider acceptance, the transfer shall remain processing until reference verification settles it, and repeated recovery shall create at most one payout.
- E04-REQ-06 / INV-7: WHEN verified success, failure, or reversal evidence is applied or replayed, PostgreSQL shall contain exactly the corresponding idempotent settlement/release/reversal posting and the derived execution status.
- INV-3 / INV-4 / OKR-1: WHEN reservations settle or release, cached balances shall equal ledger-entry sums, each transaction shall sum to zero, and user balances shall remain nonnegative.
- INV-8 / OKR-4: WHEN beneficiary transfer is reserved or dispatched, backend account, KYC, and tier gates shall be enforced against current locked state.
- INV-13 / OKR-3: WHEN simulator and verified-funds configurations are exercised, only simulated provenance shall reach mock payouts in the simulator database, verified-funds shall reject simulated/unknown provenance, and no real gateway transfer shall be called.
- E04-REQ-07 / INV-4 / INV-5 / INV-8: WHEN a verified user requests or replays a wallet-to-salary movement, the system shall move available funds once within the same database and reject insufficient balance or ineligible users.
- E04-REQ-09 / OKR-2: WHEN concurrent reservation and timeout-recovery attempts run against PostgreSQL, one execution item shall produce no more than one transfer and one payout.

## Implementation Notes

- The initial PostgreSQL integration run produced 7 passes and 5 setup errors because the configured database lacked `app_funding_mode`. The test fixture truncates tables and its target resolved to a remote host, so no further database command was run; treat the configured database as potentially modified.
- No local PostgreSQL listener or server binaries are available. PostgreSQL migration, concurrency, reservation accounting, callback, and wallet-movement integration checks remain unverified pending a disposable local test database.

## Plan Change Log

## Review Triage Log

## Design Notes

Use one shared outcome applicator for provider events and verification so both routes have identical locks, transition checks, ledger idempotency, and status derivation. Reservation remains an outstanding obligation until definitive failure or success; success converts reserve usage to gross committed usage, while a post-success reversal returns funds but preserves historical cap usage. Timeout and delayed confirmation use the same deterministic simulator reference so crash/replay scenarios cannot create a second payout. Wallet-to-salary is an internal same-database move with its own request idempotency binding, never a beneficiary transfer. Real provider submit and verify adapters stay out of scope.

## Verification

**Commands:**
- `uv run python -m compileall -q src/paysplit alembic/versions/0010_transfer_lifecycle.py tests/unit/test_transfer_state.py tests/unit/test_payment_simulator.py tests/integration/test_transfer_lifecycle.py tests/integration/test_wallet_to_salary.py` -- passed.
- `uv run pytest tests/unit/test_transfer_state.py tests/unit/test_payment_simulator.py tests/unit/test_config.py tests/unit/test_flutterwave_adapter.py` -- passed: 34 tests.
- `uv run ruff check alembic/versions/0010_transfer_lifecycle.py src/paysplit/adapters/payment/flutterwave.py src/paysplit/adapters/payment/port.py src/paysplit/adapters/payment/simulator.py src/paysplit/common/config.py src/paysplit/main.py src/paysplit/modules/auth/dependencies.py src/paysplit/modules/kyc/service.py src/paysplit/modules/salary/simulator_router.py src/paysplit/modules/splits/models.py src/paysplit/modules/splits/router.py src/paysplit/modules/splits/service.py src/paysplit/modules/splits/transfers.py src/paysplit/modules/wallets/router.py src/paysplit/modules/wallets/schemas.py src/paysplit/modules/wallets/service.py src/paysplit/modules/webhooks/router.py src/paysplit/modules/webhooks/service.py src/paysplit/worker.py tests/conftest.py tests/unit/test_config.py tests/unit/test_flutterwave_adapter.py tests/unit/test_payment_simulator.py tests/unit/test_transfer_state.py tests/integration/test_transfer_lifecycle.py tests/integration/test_wallet_to_salary.py` -- passed.

**Required before completion:** Against a disposable local PostgreSQL database, run the transfer/split/ledger and wallet-to-salary integration tests, then migrate fresh simulator and verified-funds databases and verify matching/mismatching startup modes. Do not point these tests at the configured remote database because their fixtures truncate tables.

**Manual checks:** The test DB setting resolved to a remote host; no local PostgreSQL server is installed or listening. Do not run integration tests until a disposable database is configured. Inspect provider call logs in that environment to ensure no real payout endpoint or secret was used.

## Frontend handoff

- Affected UI: `frontend/src/components/modals/RunSplitModal.tsx` and `frontend/src/pages/WalletDetailPage.tsx`. Run Now now returns beneficiary items as `pending` after a salary-to-pending-payout reservation; Wallet Detail can call the internal wallet return action.
- API contract: verified-email bearer auth. `POST /api/v1/splits/preview` and `/api/v1/splits/run-now` retain the 4.1 contracts; Run Now requires `Idempotency-Key` and returns committed item statuses. `POST /api/v1/wallets/{id}/move-to-salary` accepts positive integer `amount_kobo`, requires `Idempotency-Key`, and returns `ledger_transaction_id`. Handle 401; 403 `EMAIL_NOT_VERIFIED`, `ACCOUNT_INACTIVE`, `KYC_REQUIRED`, `TIER_LIMIT_EXCEEDED`; owner-scoped 404; 409 `ALREADY_EXECUTED`, `IDEMPOTENCY_CONFLICT`, `FUNDING_MODE_MISMATCH`, `PAYOUT_PROVIDER_UNAVAILABLE`, `SALARY_ACCOUNT_UNAVAILABLE`; 400 `INSUFFICIENT_FUNDS`; and 422 validation errors. Treat beneficiary `pending` as processing, never as paid. Terminal transfer refresh remains unavailable until a backend transfer read model exists.
- Browser-to-API acceptance: with an eligible verified user and a confirmed payment with a beneficiary rule, confirm Run Now and verify one `pending` item and the reserved salary balance, then retry with the same key and verify the execution identity is unchanged. From Wallet Detail, move a funded amount to salary, reload both balances, and replay the same key to verify no second move. Verify insufficient funds and KYC errors leave displayed balances unchanged.
- UI wiring is tracked in [frontend story 8](../../../../epic-frontend-backend-integration/tickets/story-connect-beneficiary-disbursements-wallet-to-salary.md), linked to this backend story. The story also records the remaining transfer read-model dependency.
