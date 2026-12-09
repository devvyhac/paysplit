---
title: Simulated virtual accounts and admin salary pay-ins
type: feature
ticket: ''
created: '2026-12-09'
status: built
baseline_revision: 9678d01bdef99fd2eed28dab99d26481f3877d1f
route: full
route_source: auto
risk: high
review: quick
review_source: pinned
lenses_ran: [quick]
review_loop_iteration: 0
context: [AGENTS.md, docs/PaySplit_PRD.md]
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

Implement the simulated pay-in portion of FR-32. An authorized admin can select an eligible customer, review the simulated account and active rules, and submit or replay a salary pay-in. Success means two customers receive distinct accounts and a delayed or duplicated event produces exactly one credit to the selected customer.

## Boundaries & Constraints

**Always:** Use integer NGN kobo, existing KYC and admin gates, the normalized provider event flow, and the immutable ledger. Enable the simulator for non-production demos and tests. Label simulated account details and credits in the browser.

**Never:** Contact a gateway in simulator mode or expose a public simulator credit route. Preserve existing real account assignments and ledger history. Defer simulated payouts to the transfer slice, split processing to 4.1, and split-result inspection to the later admin integration. Keep frontend stories 5 and 6 queued.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
| --- | --- | --- | --- | --- |
| FR-32 | Provision | Verified email and approved KYC | First POST returns 201 and a new account. Repeating POST returns 200 and the same number | Existing auth and KYC errors |
| FR-32 | Admin scope | Active, verified customer with active simulated account | Admin reads account and active rules. Submission uses account number for matching | 401 anonymous, 403 non-admin, 404 disabled simulator or ineligible target |
| FR-32 | Immediate or delayed | Positive integer kobo, idempotency key and bounded delay | 201 credited or 202 scheduled. Status is available by reference | 422 invalid input, 409 key reused with changed input |
| FR-32 | Replay | Repeat key or explicitly redeliver a completed event | Original result or duplicate acknowledgement. One provider event, payment, credit and split job | 404 unknown reference |
| FR-32 | Gateway isolation | Existing live assignment or public payment webhook in simulator mode | Existing assignment stays readable with its original provider | Simulator rejects live accounts. Public callbacks cannot post simulated credits |

</frozen-after-approval>

## Code Map

- `src/paysplit/main.py`, `common/config.py`, `adapters/payment/port.py` wire the current adapter. `modules/collection_accounts/service.py` already owns provider provenance, KYC and provisioning.
- `modules/webhooks/router.py` persists and deduplicates provider events. `modules/salary/service.py` matches by provider and account number, posts the credit, and enqueues the split job. `worker.py` persists and claims due jobs.
- `modules/auth/dependencies.py` exposes `require_admin`. `frontend/src/App.tsx` owns routes, `api/customer.ts` exposes role, and `components/SalaryAccountDetails.tsx` renders salary account details.

## Tasks & Acceptance

- [x] `src/paysplit/adapters/payment/simulator.py`, `main.py`, `common/config.py`, `.env.example` — Make simulated payments the development/demo path. Reject simulator mode in production. Provide deterministic bank fixtures for existing directory and resolution calls and keep real gateway tests explicitly on their adapter.
- [x] `src/paysplit/modules/collection_accounts/service.py`, `alembic/versions/0008_payment_simulator.py` — Allocate a unique synthetic numeric account under PostgreSQL uniqueness, retry collisions, and commit simulator account and ledger together. Skip identity decryption in the simulator branch. Register durable simulator requests with unique admin/key and event reference.
- [x] `src/paysplit/modules/salary/simulator_router.py`, `modules/salary/simulator_service.py`, `modules/webhooks/router.py`, `worker.py`, `main.py` — Add admin-only eligible-account, rules, submission, status and replay operations under `/api/v1/admin/simulated-pay-ins`. Extract shared event ingestion. Schedule delayed delivery durably and test crash/retry behavior. Record admin request attribution and recheck target eligibility on delivery.
- [x] `frontend/src/App.tsx`, `pages/AdminSimulatedPayInsPage.tsx`, `api/adminSimulatedPayIns.ts`, `components/SalaryAccountDetails.tsx`, `pages/AuthPage.tsx` — Add an admin simulator route, status and replay controls. Identify test account details and remove gateway-only product copy where the simulator applies.
- [x] `tests/integration/test_payment_simulator.py`, `tests/integration/test_salary_collection.py` — Verify the matrix, database concurrency, upstream isolation and unchanged legacy adapter behavior. Record auth/status/error contract and browser acceptance in the plan’s Frontend handoff.

**Acceptance Criteria**

- WHEN delivery commits, PaySplit shall record equal and opposite immutable ledger entries and one split outbox job.
- WHEN delivery runs before its scheduled time, PaySplit shall leave the salary balance unchanged.
- WHEN a registered simulator job retries after interruption, PaySplit shall reach one durable outcome without adding a second credit.

## Implementation Notes

`PAYMENT_PROVIDER=auto` selects the simulator in development and tests and selects Flutterwave in production. Set `PAYMENT_PROVIDER=flutterwave` to exercise the gateway explicitly. The application rejects an explicit simulator setting in production. Migration `0008_payment_simulator` adds the request and outcome records and reuses the existing collection account uniqueness constraint and job queue.


## Plan Change Log

## Review Triage Log

- Quick review found four medium issues, one low issue, and one external verification gap.
- Medium, patched — The browser persists an uncertain submission’s key by admin and payload until the server confirms the request. Browser verification covered reload and submission of a different payload before retrying.
- Medium, patched — Admin sign-in retains the normal dashboard landing. Navigation exposes the simulator only after its API responds successfully.
- Medium, patched — Downgrade deletes simulator delivery jobs. The worker dead-letters orphaned simulator jobs under lock and continues processing.
- Medium, downstream design corrected — The split design binds jobs and sweeps to the persisted provider and requires a separate ledger database before real disbursements can use gateway funds.
- Low, patched — The split design starts from the current Alembic head, including the simulator migration.
- Defer — Real gateway acceptance is outside the approved simulator release. The existing live account-resolution gap remains recorded in the prerequisite retrospective.

## Design Notes

Convert admin submission into a provider event server-side and share event ingestion with the normal webhook. Route both immediate and job delivery through the same transaction boundary. Keep simulator and gateway references distinct. Treat a scheduled request and a credited payment as distinct states. Show split processing as pending implementation while only its queued job exists.

## Verification

- Run the simulator and salary collection integration tests against disposable PostgreSQL, plus the existing Flutterwave adapter tests.
- Run Ruff and the frontend build. In a browser, provision two accounts, submit a delayed pay-in as admin, observe the status and replay the event. Verify one ledger credit to the intended account and denial for a customer session.

The full suite passed all 111 tests against a disposable PostgreSQL database migrated through revision 0008. Ruff passed for the changed Python files, the targeted mypy check passed, and the frontend production build passed. Repository-wide Ruff still reports a pre-existing long line in `src/paysplit/modules/auth/service.py:243`.

## Frontend handoff

- In the customer dashboard, **Salary Account Setup** uses `GET /api/v1/salary-account` and `POST /api/v1/salary-account`. Provisioning returns 201 for a new account and 200 for an existing active assignment. The frontend identifies simulated details via `provider=simulator`, while existing live assignments retain their provider. Anonymous requests receive 401. Existing email and KYC gates can return 403. A missing account returns 404 on GET.
- The browser route `/admin/simulated-pay-ins` lists eligible customers through `GET /api/v1/admin/simulated-pay-ins/customers` and reads the chosen account and active rules through `GET /customers/{customer_id}` under the same API base. Eligibility requires an active customer role, verified email, approved KYC, and an active NGN simulated account. Active rules include destination names and are sorted by priority and creation time. Rule values use decimal strings representing kobo for fixed amounts and basis points for percentages so the browser preserves their full integer precision.
- Submit to `POST /api/v1/admin/simulated-pay-ins` with a customer ID, positive integer amount in NGN kobo up to JavaScript’s safe integer limit, a whole-second delay from 0 through 3600, and an `Idempotency-Key` header. A first submission returns 201 when credited or 202 when scheduled. Repeating the key with the same inputs returns 200 and the current outcome. A changed payload for that admin and key returns 409. Invalid input returns 422.
- `GET /{reference}` under the admin API base shows scheduled, credited, or failed status. A completed credit can be redelivered through `POST /{reference}/replay`, which returns 200 and acknowledges the duplicate. Anonymous access returns 401 and non-admin access returns 403. A disabled simulator, ineligible selection, or unknown reference returns 404. A delayed request displays a failed status if the customer loses eligibility before delivery.
- A credited request displays that the split job is queued. Story 4.1 owns split processing, later admin integration owns split-result inspection, and the customer dashboard’s ledger-backed balance remains tracked by [frontend story 4](../epic-frontend-backend-integration/tickets/story-verify-ledger-backed-balance.md).
- Browser-to-API acceptance passed on disposable PostgreSQL. Two approved customers each provisioned a distinct ten-digit simulated account. The admin selected one customer, saw the account and its active Savings rule, and submitted a 12,500-kobo credit with a four-second delay. The browser showed scheduled, then credited, and acknowledged replay as a duplicate. PostgreSQL contained one provider event, one salary payment, one ledger transaction with equal and opposite 12,500-kobo entries, and one queued split job for that reference. The other customer’s salary balance stayed at zero. A customer session saw the access-denied screen and received HTTP 403 from the admin API.
