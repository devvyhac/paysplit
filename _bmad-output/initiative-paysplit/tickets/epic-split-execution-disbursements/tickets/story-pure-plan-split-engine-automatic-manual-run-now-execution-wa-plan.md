---
title: 'Pure plan_split engine, automatic/manual Run Now execution & wallet allocations'
type: feature
ticket: '1'
created: '2026-12-09'
status: built
baseline_revision: 'ea70c1b'
route: full
route_source: auto
risk: high
review: quick
review_source: pinned
lenses_ran: [quick]
review_loop_iteration: 0
context:
  - _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md
  - _bmad-output/initiative-paysplit/tickets/epic-split-execution-disbursements/arch-epic-split-execution-disbursements/arch-epic-split-execution-disbursements.md
  - _bmad-output/initiative-paysplit/tickets/epic-split-execution-disbursements/arch-epic-split-execution-disbursements/contract.yaml
  - docs/PaySplit Backend Master Build Specification for AI Agents.md
  - _bmad-output/epic-frontend-backend-integration/tickets/tickets.toml
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Traces:** E04-REQ-01, E04-REQ-02, E04-REQ-03, E04-REQ-09, INV-1, INV-2, INV-5, INV-8, INV-10, INV-11, INV-12, INV-13, OKR-1, OKR-2, OKR-3, OKR-4

**Problem:** Confirmed simulated pay-ins enqueue `execute_split`, but no planner, API, or worker handler consumes it. Preview and manual execution are absent, leaving wallet funding unverified and triggers unsafe.

**Approach:** Add deterministic kobo planning and a PostgreSQL-serialized path shared by jobs and Run Now, plus read-only Preview and atomic wallet postings. Prove these behaviors in PostgreSQL; record the browser handoff and linked frontend story.

## Boundaries & Constraints

**Always:** INV-1 integer kobo/NGN; INV-2 balanced immutable postings; INV-5 database idempotency; INV-8 backend KYC gating; INV-10 percentages use original base; INV-11 skip shortfall and continue; INV-12 retain remainder; INV-13 keep provider SDKs out of core.

**Never:** Implement beneficiary transfer reservation/dispatch or settlement owned by 4.2; implement sweeps, lease recovery, or reconciliation owned by 4.3; trust client or job payload amounts/ownership over persisted payment and ledger data; make Preview persist executions, postings, audit entries, jobs, or key bindings; allow a mixed plan with a positive beneficiary allocation to partially post wallet items before 4.2 reservation support exists.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| E04-REQ-01, INV-10–12 | Plan | Base, available, rules | Stable order; base percentage; allocate or skip; conserve remainder | Reject invalid money |
| E04-REQ-02, INV-5 | Race | Confirmed payment; job vs Run Now | One execution/posting per item; replay no-op | Loser reads winner |
| E04-REQ-03 | Preview / Run Now | Owned payment; verified email | Preview no writes; keyed confirmed run commits once | 401/403/404/409/422 |
| E04-REQ-09, OKR-1–2 | PostgreSQL | Simulated pay-in and race | Auto execution; unique posts; zero-sum and nonnegative | Missing job, duplicate or drift fails |
</frozen-after-approval>

## Code Map

- `salary/service.py::process_pay_in_webhook` -- confirmed pay-in persists credit and stable `split:<payment_id>` job.
- `salary/{models.py,simulator_service.py}`, `worker.py` -- add simulated provenance; register/dispatch the currently unhandled job. 4.3 owns recovery.
- `core/ledger_rules.py`, `modules/ledger/service.py` -- reuse pure money and caller-transaction posting/locking/idempotency APIs.
- `modules/{rules,wallets,beneficiaries,kyc}/` -- active owner-scoped inputs and current gates.
- `main.py`, auth dependencies, existing routers/schemas and `common/errors.py` -- `/splits` API conventions.
- `alembic/versions/0008_payment_simulator.py`; `tests/conftest.py` and salary/simulator integration tests -- migration baseline and PostgreSQL fixtures; add table cleanup.
- Frontend `RunSplitModal.tsx`, `mockClient.ts`, `AdminSimulatedPayInsPage.tsx` -- currently mock-only; follow-up owns API wiring.

## Tasks & Acceptance

**Execution:**
- [x] Core planner/unit tests -- stable order, rounding, skips and conservation.
- [x] Salary/split models and additive migration -- provenance, unique execution/key, snapshots and posting links.
- [x] Split service/schemas/router and `main.py` -- read-only Preview and verified-email, owner-scoped Run Now.
- [x] Shared service and worker -- stable locks, authoritative inputs, gates, atomic wallet postings; defer positive beneficiary plans until 4.2.
- [x] Salary ingestion and PostgreSQL tests -- provenance, auto execution, Preview write isolation, mixed-trigger one-posting race.
- [x] Backend story and frontend ticket/story -- required handoff, browser check, linked API-wiring follow-up.

**Acceptance Criteria:**
- E04-REQ-01 / INV-10–12: WHEN rules are planned, the system shall allocate or skip deterministically, calculate percentages on original base and conserve funds.
- E04-REQ-02 / INV-2 / INV-5: WHEN job and Run Now race, PostgreSQL shall store one execution and one balanced wallet posting per item.
- E04-REQ-03: WHEN Preview is called, the API shall return a plan without persisted state changes; confirmed Run Now shall commit once.
- E04-REQ-09 / OKR-1–2: WHEN concurrency proof runs, postings shall be unique and balanced, with nonnegative user balances.
- OKR-3 / OKR-4: WHEN simulator pay-in is confirmed, eligible wallet-only execution shall use server provenance and backend gates.

## Implementation Notes

- PostgreSQL verification ran on a temporary isolated schema and dropped it afterward. An earlier attempt applied migration 0009 and fixture-truncated the configured Neon schema; that target reported zero users/payments. Final behavior tests ran in the isolated schema.
- Browser-to-API acceptance remains pending frontend story 7, which is blocked on a salary-payment history API that supplies `salary_payment_id`.
- Verification passed: 24 affected unit/integration tests in one run and the added inactive-user case in a separate run; changed Python files passed Ruff.

## Plan Change Log

## Review Triage Log

- **Pass 1 (`quick`)**: high=0, medium=0, low=0, false=0, maybe-false=0. No findings reported.

## Design Notes

- Unique payment execution is the race arbiter; row locks stabilize inputs. Preview never calls commitment code.
- Defer positive-beneficiary plans until 4.2; wallet-only plans may commit.
- Browser acceptance waits for the linked frontend story to replace mock calls.

## Verification

**Commands:**
- `uv run pytest tests/unit/test_split_engine.py` -- expected: deterministic and conservation cases pass.
- `uv run pytest tests/integration/test_split_execution.py tests/integration/test_payment_simulator.py` -- expected: disposable PostgreSQL confirms automatic pay-in execution, zero Preview financial writes, and one execution/one wallet posting under competing automatic and Run Now calls.
- `uv run alembic upgrade head` against a fresh disposable PostgreSQL database -- expected: additive migration succeeds from `0008_payment_simulator` and schema constraints exist.
- `uv run ruff check alembic/env.py alembic/versions/0009_split_execution.py src/paysplit/main.py src/paysplit/modules/auth/dependencies.py src/paysplit/modules/salary/models.py src/paysplit/modules/salary/service.py src/paysplit/worker.py src/paysplit/core/split_engine.py src/paysplit/modules/splits tests/conftest.py tests/integration/test_split_execution.py tests/integration/test_payment_simulator.py tests/integration/test_salary_collection.py tests/unit/test_split_engine.py` -- expected: changed Python files pass lint.

## Frontend handoff

- Affected UI: the existing Run Now flow in `frontend/src/components/modals/RunSplitModal.tsx`, launched from Dashboard and Split Rules. It currently computes and commits against mock state.
- API contract: verified-email bearer auth; `POST /api/v1/splits/preview` accepts `salary_payment_id` and returns a read-only advisory plan plus `blockers`. `POST /api/v1/splits/run-now` accepts `salary_payment_id` and `confirm: true`, requires `Idempotency-Key`, and returns the committed execution identity and current item statuses. The frontend must handle 401; 403 `EMAIL_NOT_VERIFIED`, `ACCOUNT_INACTIVE`, `KYC_REQUIRED`, `TIER_LIMIT_EXCEEDED`; owner-scoped 404; 409 `UNCONFIRMED_PAYMENT`, `ALREADY_EXECUTED`, `IDEMPOTENCY_CONFLICT`, `NO_ALLOCATIONS`, `BENEFICIARY_RESERVATION_UNAVAILABLE`, `FUNDING_MODE_MISMATCH`; and 422 validation errors.
- Browser-to-API acceptance: with a verified user and an owned confirmed payment having only wallet-positive rules, open the Run Now modal, compare the preview order and amounts to `POST /splits/preview`, verify preview leaves execution and balances unchanged, confirm Run Now, then reload salary and wallet balances and verify the committed values. Retry the same key and confirm the execution ID is unchanged. Browser verification remains pending until the linked frontend story replaces mock calls.
- Required UI wiring is tracked in [frontend story 7](../../../../epic-frontend-backend-integration/tickets/story-connect-split-preview-run-now.md). It depends on this backend story for preview/run and on a future salary-payment history API to supply the payment ID. Positive beneficiary plans stay blocked until backend story 4.2 adds reservation support.
