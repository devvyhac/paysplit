# Tool choices

The main design choices in the PaySplit backend, what each one costs, and where to read the code.
Setup and usage are in the [README](README.md).

**Payouts can be mocked in test mode.** With `PAYSTACK_MOCK_TRANSFERS=true`, pay-ins stay real
Paystack test events, but each beneficiary payout is marked `success` without calling Paystack:
the ledger is debited and no money reaches a bank account. See
[Providers](#providers-paystack-didit-brevo).

- [Framework: FastAPI with synchronous SQLAlchemy](#framework-fastapi-with-synchronous-sqlalchemy)
- [Database: PostgreSQL](#database-postgresql)
- [Ledger: double entry with a cached balance](#ledger-double-entry-with-a-cached-balance)
- [Background work: a job outbox in PostgreSQL](#background-work-a-job-outbox-in-postgresql)
- [Providers: Paystack, Didit, Brevo](#providers-paystack-didit-brevo)

## Framework: FastAPI with synchronous SQLAlchemy

**Choice.** FastAPI with Pydantic schemas, and SQLAlchemy 2 in synchronous mode.

**Why it fits.** Request and response schemas validate input and generate the API docs at
`/docs`. Each money operation reads as ordinary sequential code inside one database session, with
no `await` between taking a row lock and committing. Authentication is a per-route dependency,
and a test fails if a route is neither declared public nor guarded.

**Trade-off.** Concurrency for normal routes is bounded by the server's thread pool and the
database connection pool. The three webhook routes are `async def` (they need the raw request
body) but do their database work synchronously, so that work blocks the event loop while it runs.
Only the Paystack pay-in parsing, which calls Paystack, is moved to a thread.

**Code.**

- Application factory: [`main.py`](src/paysplit/main.py) (`create_app`)
- Sessions: [`common/db.py`](src/paysplit/common/db.py)
- Webhook routes: [`modules/webhooks/router.py`](src/paysplit/modules/webhooks/router.py)
- Route guard test:
  [`test_route_enumeration.py`](tests/security/test_route_enumeration.py)

## Database: PostgreSQL

**Choice.** PostgreSQL for application data, the ledger and the job queue.

**Why it fits.** The money rules lean on the database, not only on application code:

- `SELECT ... FOR UPDATE` serialises postings to the same account.
- `FOR UPDATE SKIP LOCKED` lets several workers claim jobs without taking the same one.
- Unique and partial unique indexes reject a second ledger posting for one idempotency key, a
  second split run for one salary payment, and a second live transfer for one payout.
- A check constraint keeps salary and wallet balances from going negative.
- Triggers reject `UPDATE` and `DELETE` on ledger transactions, ledger entries and audit logs,
  and on the stored funding mode.

**Trade-off.** The code is tied to PostgreSQL, and integration tests need a real server. The
triggers are created by the Alembic migrations only, so a schema built from the models alone does
not have them.

**Code.**

- Ledger tables and triggers:
  [`0003_ledger_core.py`](alembic/versions/0003_ledger_core.py)
- Audit log trigger:
  [`0001_auth_audit_jobs.py`](alembic/versions/0001_auth_audit_jobs.py)
- One live transfer per payout:
  [`0015_transfer_retry.py`](alembic/versions/0015_transfer_retry.py)
- Fixed funding mode:
  [`0010_transfer_lifecycle.py`](alembic/versions/0010_transfer_lifecycle.py)

## Ledger: double entry with a cached balance

**Choice.** Every movement of money is a transaction of signed entries in integer kobo that sum
to zero, in one currency. Entries are never edited; a correction is a new, opposite transaction.
Each account also stores its current balance.

| Event | From | To |
| --- | --- | --- |
| Salary pay-in | external | salary |
| Wallet allocation | salary | wallet |
| Payout reserved | salary | pending payout |
| Payout succeeded | pending payout | external |
| Payout failed | pending payout | salary |
| Payout reversed after success | external | salary |
| Wallet moved back | wallet | salary |

Reserving a payout before sending it means the same money cannot be allocated twice while a
transfer is in flight.

**Why it fits.** Balances can be explained entry by entry and recomputed from them. Paystack
holds the real money in one merchant balance, so this ledger is the only record of what belongs to
which user.

**Trade-off.**

- Reads are cheap because of the cached balance, but it is a second copy of the truth.
  `verify_account` compares it with the sum of entries; no scheduled job runs that comparison yet.
- The zero-sum rule is enforced by the application (`post_transaction`), not by a database
  constraint. SQL run directly against the database could break it.
- Postings lock every account they touch, including the shared external and pending payout
  accounts, so postings through those accounts run one at a time. This favours correctness over
  throughput.

**Code.**

- Pure rules and posting plans: [`core/ledger_rules.py`](src/paysplit/core/ledger_rules.py)
- Locking, idempotency, reversal, balance check:
  [`modules/ledger/service.py`](src/paysplit/modules/ledger/service.py)
- Split planning (priority order, full amount or skip, percentages of the salary total, floored
  to whole kobo): [`core/split_engine.py`](src/paysplit/core/split_engine.py)
- Tests: [`test_ledger_core.py`](tests/integration/test_ledger_core.py), including immutability,
  concurrent debits and cache tampering

## Background work: a job outbox in PostgreSQL

**Choice.** A `jobs` table instead of a message broker. A request writes its job in the same
database transaction as the change that needs it. A worker, embedded in the API process or run
with `python -m paysplit.worker`, claims due jobs and runs them. Splits, transfer dispatch and
verification, and email go through it.

**Why it fits.** A salary credit and its split job commit together or not at all, and so do a
payout reservation and its dispatch job. There is no second system to run. Failed email and split
jobs retry with exponential backoff and end as `dead_letter`. The worker calls the payment
provider outside any database transaction, and after an uncertain answer (a timeout, for example)
it looks the transfer up by our reference instead of sending it again.

**Trade-off.**

- Polling adds delay: an idle worker backs off, by default up to 60 seconds between checks.
- A job left in `processing` by a worker that crashed mid-job waits out a lease (default 10
  minutes) before reconciliation reclaims it. An email whose send had started is not sent again,
  so it may be lost ([`reconciliation/service.py`](src/paysplit/modules/reconciliation/service.py)).
- The queue shares the database's capacity with the API.

**Code.**

- Queue, worker and retry rules: [`worker.py`](src/paysplit/worker.py) (`enqueue_job`,
  `_claim_next_job`, `_process_transfer_job`)
- Same-transaction enqueue:
  [`modules/salary/service.py`](src/paysplit/modules/salary/service.py),
  [`modules/splits/transfers.py`](src/paysplit/modules/splits/transfers.py)
- Tests: [`test_transfer_lifecycle.py`](tests/integration/test_transfer_lifecycle.py),
  [`test_standalone_worker.py`](tests/integration/test_standalone_worker.py)

## Providers: Paystack, Didit, Brevo

Each provider sits behind a port in `adapters/`, so tests and local runs can use fakes or the
payment simulator. The cost is an extra layer, and provider behaviour still shows through (OTP on
transfers, for example).

### Paystack: pay-ins and payouts

**Choice.** A Paystack dedicated virtual account per user for pay-ins, and Paystack transfers for
payouts.

**How it is protected.** Webhooks are checked with HMAC-SHA512 over the raw body, deduplicated in
`provider_events`, and a pay-in is confirmed with Paystack's verify-transaction call before it is
credited. The one exception is a `sim_` reference with a test or empty key outside production.

**Trade-off.**

- A virtual account only receives. Payouts leave from the merchant's Paystack balance, which must
  be funded, and per-user balances exist only in our ledger.
- If Paystack asks for an OTP to confirm a transfer, an unattended worker cannot supply it, so the
  payout is marked failed and the reserved money returns to the salary account.
- Pay-in and transfer webhooks have separate routes (`/webhooks/payments` and
  `/webhooks/transfers`), and the pay-in route does not apply transfer events. With Paystack's
  single webhook URL pointed at the pay-in route, payouts settle through the worker's status
  lookups instead.

**Mock payouts.** Because a test account may be unable to send transfers,
`PAYSTACK_MOCK_TRANSFERS=true` fakes only the send. It is off by default, startup fails if it is
on with a key that is not `sk_test_` or with `APP_ENV=production`, and mocked transfers have a
provider ID starting `mock_`. Behaviour is described in the
[README](README.md#mock-payouts-test-mode).

**Code.**

- Adapter, including `MockTransferPaystackAdapter`:
  [`adapters/payment/paystack.py`](src/paysplit/adapters/payment/paystack.py)
- Simulator: [`adapters/payment/simulator.py`](src/paysplit/adapters/payment/simulator.py)
- Startup guards: [`common/config.py`](src/paysplit/common/config.py)
- Tests: [`test_salary_collection.py`](tests/integration/test_salary_collection.py),
  [`test_mock_transfers.py`](tests/integration/test_mock_transfers.py),
  [`test_paystack_transfers.py`](tests/unit/test_paystack_transfers.py)

### Didit: identity verification

**Choice.** Didit for BVN/NIN and liveness checks, selected by country through
`VerificationRouter`.

**Trade-off.** Only Nigeria (`NG`) is wired up; another country needs another adapter.

**Code.** [`adapters/verification/`](src/paysplit/adapters/verification/),
[`modules/kyc/service.py`](src/paysplit/modules/kyc/service.py)

### Brevo: transactional email

**Choice.** Brevo, called from the worker so a slow or failing send does not hold up a request.

**Trade-off.** Email arrives only as fast as the worker polls. A Resend adapter is also in the
repository but is not wired into the app.

**Code.** [`adapters/email/brevo.py`](src/paysplit/adapters/email/brevo.py)
