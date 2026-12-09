---
title: "Pure plan_split engine, automatic/manual Run Now execution & wallet allocations"
id: 1
type: story
epic: epic-split-execution-disbursements
created: "2026-12-09"
risk: high
covers:
  - E04-REQ-01
  - E04-REQ-02
  - E04-REQ-03
  - E04-REQ-09
invariants: [INV-1, INV-2, INV-5, INV-8, INV-10, INV-11, INV-12, INV-13]
after: ["2.2", "3.2"]
context:
  - ../arch-epic-split-execution-disbursements/arch-epic-split-execution-disbursements.md
  - ../arch-epic-split-execution-disbursements/contract.yaml
  - ../../../../epic-frontend-backend-integration/tickets/tickets.toml
---

# Pure plan_split engine, automatic/manual Run Now execution & wallet allocations

## User story

As a verified PaySplit user, I want a confirmed salary payment planned against my active rules and executed once, so that wallet allocations are correct, auditable, and safe to retry.

## Scope and constraints

- Plan integer NGN kobo deterministically by ascending `(priority, created_at, id)`. Calculate percentages from the original confirmed payment amount using floor division by 10,000 basis points. Allocate a rule in full or skip it; continue after skips and retain the remainder in salary.
- Persist server-assigned pay-in provenance and immutable rule/destination snapshots. The confirmed salary payment, linked posted credit, persisted owner, currency, provenance and locked ledger balances are authoritative; ignore amounts, currency, user identity and funding claims in the job payload.
- Serialize automatic jobs and manual Run Now through the same service. Enforce one execution per salary payment and one successful manual idempotency-key binding per user in PostgreSQL. Post wallet allocations through the existing balanced, idempotent ledger service inside the execution transaction.
- Require active account, approved KYC and tier eligibility for new commitments. Use Africa/Lagos calendar-day and calendar-month windows and reject the whole run when an allocation exceeds its applicable limit.
- Before story 4.2 provides beneficiary reservation, defer a plan with any positive beneficiary allocation as a whole. Do not persist the execution, items, wallet postings or manual key binding. Wallet-only allocations may commit; beneficiary rules skipped by the planner do not block those plans.
- Preview is advisory and read-only. It must not create executions, items, postings, audit records, jobs or key bindings. This story does not implement transfer reservation/dispatch or story 4.3 sweeps, lease recovery or reconciliation.

## API contract

Both operations require a verified-email bearer token and are owner-scoped.

### `POST /api/v1/splits/preview`

Request: `{"salary_payment_id": "<uuid>"}`. Return `200` from a consistent read snapshot with `salary_payment_id`, `currency`, `base_amount_kobo`, `available_amount_kobo`, `remaining_kobo`, ordered `items`, and readiness `blockers`. Each item contains `ordinal`, `rule_id`, `destination_type`, `destination_id`, `requested_kobo`, `available_before_kobo`, `allocated_kobo`, `status` (`allocate` or `skipped`) and `reason` (`destination_unavailable`, `zero_amount`, or `insufficient_funds`). Preview items omit persisted IDs. Possible readiness blockers: `ACCOUNT_INACTIVE`, `KYC_REQUIRED`, `TIER_LIMIT_EXCEEDED`, `NO_ALLOCATIONS`, `BENEFICIARY_RESERVATION_UNAVAILABLE`.

### `POST /api/v1/splits/run-now`

Request: `{"salary_payment_id": "<uuid>", "confirm": true}` with a required `Idempotency-Key` header. Return `200` with the common amount and item fields plus `execution: {id, trigger, status}`. Trigger is `manual`; item statuses are `pending`, `success`, `failed`, `skipped`, or `reversed`; execution status is `pending`, `successful`, `partially_completed`, or `failed`. Repeating the same key for the same payment returns the original execution identity and current statuses. A key already bound to another payment, or an execution started by another trigger/key, returns `409`.

### Errors

- `401`: unauthenticated.
- `403`: `EMAIL_NOT_VERIFIED`, `ACCOUNT_INACTIVE`, `KYC_REQUIRED`, or `TIER_LIMIT_EXCEEDED`.
- `404`: payment unknown or owned by another user.
- `409`: `UNCONFIRMED_PAYMENT`, `ALREADY_EXECUTED`, `IDEMPOTENCY_CONFLICT`, `NO_ALLOCATIONS`, `BENEFICIARY_RESERVATION_UNAVAILABLE`, or `FUNDING_MODE_MISMATCH`.
- `422`: request validation error.

## Acceptance criteria

1. **Deterministic planning.** Fixed and percentage rules sort by priority, creation time and UUID. Percentage requests use original base and floor rounding. Unavailable, zero and insufficient rules skip in that order; insufficient funds do not partially fill a rule or stop later rules. Allocations plus retained remainder equal available funds, including zero-rule, single-rule and exact-fit cases.
2. **Authoritative inputs.** Only a credited payment with a matching posted salary credit can be planned or executed. Available funds equal `min(original credited amount, posted salary balance)`. Ownership, account state, active rules, destination state, KYC, limits and funding provenance are checked server-side from persisted state.
3. **Preview isolation.** An owned, confirmed, unexecuted payment returns a stable plan and readiness blockers without financial or other persisted writes. Foreign payments return the owner-scoped `404`; unconfirmed or already executed payments return `409`.
4. **Atomic wallet execution.** A confirmed, eligible wallet-only run stores one execution and immutable item snapshots and posts each positive wallet allocation as a balanced, immutable ledger transaction with the item ID as its idempotency key. Any failure rolls back all execution and financial writes. Ledger balances remain nonnegative and remainder stays in salary.
5. **Whole-run beneficiary deferral.** If any beneficiary rule has a positive allocation before 4.2, Run Now returns `409 BENEFICIARY_RESERVATION_UNAVAILABLE`; automatic work is deferred with bounded backoff. No execution, item, wallet posting or manual key binding is stored for that attempt.
6. **Automatic/manual idempotency.** A confirmed pay-in enqueues `execute_split` under `split:<salary_payment_id>`. The worker reloads payment and ledger state by ID and invokes the shared execution service. Automatic replay is a no-op; a matching manual replay returns the winner. PostgreSQL uniqueness and payment/owner row locks arbitrate mixed-trigger races.
7. **Audit and eligibility.** Successful execution and wallet postings commit with their audit record. KYC, active-account and per-transfer/daily/monthly limits are enforced before the commitment; limit reads serialize on the user row and use Lagos calendar windows.

## Verification

- `uv run pytest tests/unit/test_split_engine.py`: stable ordering/tie-breaks, original-base percentage floor, skips, continue-after-skip and conservation.
- `uv run pytest tests/integration/test_split_execution.py tests/integration/test_payment_simulator.py`: disposable PostgreSQL proves simulator pay-in job execution, Preview write isolation, wallet posting balance, idempotent replay and concurrent automatic/manual uniqueness.
- `uv run alembic upgrade head` against a fresh disposable PostgreSQL database from `0008_payment_simulator`: additive migration and schema constraints succeed.
- `uv run ruff check src/paysplit tests`: no lint errors in changed Python files.

## Frontend handoff

- **Affected UI/action:** `frontend/src/components/modals/RunSplitModal.tsx`, opened from Dashboard and Split Rules. It currently builds a local plan and calls mock execution.
- **API operations:** verified-email bearer auth; `POST /api/v1/splits/preview` takes an owned `salary_payment_id` and returns the advisory plan plus `blockers`; `POST /api/v1/splits/run-now` takes `salary_payment_id` and `confirm: true`, requires `Idempotency-Key`, and returns the committed execution and current item statuses. The frontend must handle `401`, `403 EMAIL_NOT_VERIFIED`/`ACCOUNT_INACTIVE`/`KYC_REQUIRED`/`TIER_LIMIT_EXCEEDED`, owner-scoped `404`, `409 UNCONFIRMED_PAYMENT`/`ALREADY_EXECUTED`/`IDEMPOTENCY_CONFLICT`/`NO_ALLOCATIONS`/`BENEFICIARY_RESERVATION_UNAVAILABLE`/`FUNDING_MODE_MISMATCH`, and `422` validation errors.
- **Browser-to-API acceptance:** with a verified user and owned confirmed payment having only wallet-positive rules, preview in the modal and compare order/amounts to the API; verify no execution or balance writes; confirm Run Now; reload salary and wallet balances from backend reads; retry the same key and confirm the execution ID is unchanged. A mixed positive-beneficiary plan must remain uncommitted until story 4.2.
- **Pending frontend delivery:** [frontend story 7](../../../../epic-frontend-backend-integration/tickets/story-connect-split-preview-run-now.md) owns replacing mock calls and browser verification. It is blocked on a salary-payment history/read API to provide the payment ID, and positive-beneficiary UI completion is blocked on backend story 4.2 reservation support. Browser-to-API acceptance is pending that wiring.
