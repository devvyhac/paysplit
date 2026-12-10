# PaySplit

PaySplit is a salary-splitting backend for Nigerian users. Salary lands in a dedicated virtual
bank account. PaySplit then divides it, according to priority-ordered rules, between internal
savings wallets and external bank beneficiaries, with every movement recorded in a
double-entry ledger.

Built with FastAPI, SQLAlchemy 2 and PostgreSQL. Payments run through Paystack, identity
verification through Didit, and transactional email through Brevo.

- **Live URL:** <https://paysplit-9juz.onrender.com>
- **Payouts can be mocked in test mode.** With `PAYSTACK_MOCK_TRANSFERS=true`, beneficiary
  payouts are marked successful and no money reaches a bank account. See
  [Mock payouts](#mock-payouts-test-mode).
- **Why these tools:** [TOOL_CHOICES.md](TOOL_CHOICES.md) covers each main choice, its
  trade-off and the code behind it.

## Contents

- [How it works](#how-it-works)
- [Features](#features)
- [Requirements](#requirements)
- [Tool choices](TOOL_CHOICES.md)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Running in the sandbox](#running-in-the-sandbox)
- [Admin accounts](#admin-accounts)
- [API overview](#api-overview)
- [Known limitations](#known-limitations)
- [Postman collection](#postman-collection)
- [Testing and code quality](#testing-and-code-quality)
- [Project layout](#project-layout)
- [Security notes](#security-notes)
- [Paystack webhook forwarder](#paystack-webhook-forwarder-optional)

## How it works

1. A user registers, verifies their email and completes KYC (BVN or NIN).
2. KYC approval opens a **salary account**, a dedicated virtual account (NUBAN) backed by a
   ledger account (see [Salary account setup](#salary-account-setup)).
3. Salary arrives at that account. A Paystack webhook (or the admin simulator in development)
   credits the ledger.
4. The user defines **split rules**, each with a priority, a destination (a wallet or a
   beneficiary) and an amount (a fixed sum or a percentage of the salary).
5. A **split** previews the plan, then runs it once per salary payment. Wallet allocations
   move money inside the ledger. Beneficiary payouts become bank transfers that the worker
   dispatches and reconciles. Once no salary is waiting to be split, the user can also split
   [what is left in the salary account](#splitting-the-leftover-balance).
6. Every step appears in the transaction history, with PDF receipts and CSV or PDF statements.

All amounts are integers in **kobo**. Percentages are stored as basis points (10000 = 100%).

## Features

| Area | What it does |
| --- | --- |
| Auth | Registration, email verification (link or 6-digit code), login, refresh-token rotation with family revocation, password reset |
| Profile and KYC | Country and phone (stored as E.164), expected payday, BVN/NIN verification with liveness check |
| Salary account | Dedicated virtual account per user, ledger-backed balance, idempotent pay-in handling |
| Wallets | Purpose-based savings wallets with optional targets, archive guards, move-back-to-salary |
| Beneficiaries | Bank list, account-name resolution, encrypted full account numbers, masked responses |
| Split rules | Priority ordering, fixed or percentage amounts, draft, active and paused lifecycle |
| Splits | Advisory preview, confirmed run with idempotency key, per-rule outcomes, run history |
| Transfers | Outbox-driven dispatch, status reconciliation, transfer webhooks |
| Transactions | Filterable history, receipts (PDF), statements (CSV, PDF) |
| Balances and salary payments | `GET /api/v1/balances`; paginated `GET /api/v1/salary-payments` and `/{id}`, each showing the split that used the payment |
| Data export | Owner-only JSON download of the user's own data, account numbers masked |
| Notifications | Email and in-app notification on salary received, successful payout, failed or reversed payout, and identity verification result; in-app when a split completes or skips rules |
| Operations | Audit log, rate limiting, health probes, admin inspection API, admin pay-in simulator |

## Requirements

- Python 3.12 or newer
- [uv](https://docs.astral.sh/uv/) for dependency management
- PostgreSQL 16 (Docker Compose file included)

## Quick start

```bash
# 1. Install dependencies from the lockfile
uv sync

# 2. Start PostgreSQL
docker compose up -d postgres

# 3. Create your environment file
cp .env.example .env
```

Open `.env` and set the values that have no usable default:

```bash
# JWT signing secret (32+ bytes)
python -c "import secrets; print(secrets.token_hex(32))"

# PII encryption key (a Fernet key)
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Put those in `JWT_SECRET` and `PII_ENCRYPTION_KEY`, and set `BREVO_API_KEY` to any non-empty
value if you are not sending real email yet. Then:

```bash
# 4. Apply database migrations
uv run alembic upgrade head

# 5. Start the API (port 8000)
uv run uvicorn paysplit.main:create_app --factory --reload --port 8000
```

Check it is running:

```bash
curl localhost:8000/health/live
```

Interactive API documentation is served at <http://localhost:8000/docs>. The same OpenAPI document,
with request and response examples and the error codes of each route, is committed as
[`openapi.json`](openapi.json). After changing the API, rewrite it with
`uv run python -m paysplit.openapi`; a test fails while it is out of date.

By default an embedded worker runs inside the API process. It sends email, dispatches
transfers and reconciles their status. Set `RUN_EMBEDDED_WORKER=false` to run without it.

### Reconciliation

At startup and every `RECONCILIATION_INTERVAL_SECONDS` (default 300) the worker:

- compares every ledger account's cached balance with the sum of its entries. A mismatch is
  logged and written to `audit_logs` (`reconciliation.balance_mismatch`). Balances are never
  changed automatically.
- reclaims jobs left `processing` for longer than `WORKER_JOB_LEASE_SECONDS` (default 600). An
  email whose send had already started is not sent again; it is dead-lettered and audited
  (`reconciliation.email_delivery_unknown`).
- re-queues `pending` or `processing` payouts that have no job. A `processing` payout is looked
  up by its reference and is never submitted again.
- queues a split for salary that is still waiting once its owner can be split: active user,
  approved KYC, active salary account and at least one active rule (see
  [catching up on waiting salary](#catching-up-on-waiting-salary)).

`GET /api/v1/admin/reconciliation?from=&to=` compares pay-ins and transfers with Paystack's own
records for the period (default the last 30 days, at most 92) and reports:

- `missing_locally`: Paystack has a pay-in, or a PaySplit transfer, that we do not.
- `missing_at_provider`: we have a pay-in or a submitted payout that Paystack does not.
- `amount_mismatch` and `status_mismatch`, and pay-ins that matched no salary account.
- every ledger account whose cached balance differs from its entries.

It reads Paystack on each call and changes nothing. Test pay-ins, mock transfers and simulator
records are counted as excluded, not reported. Anything newer than 10 minutes that may still be
settling is left out. Under the payment simulator only the ledger and unmatched pay-in checks apply.
Every payout that ends `success`, `failed` or `reversed` is written to `audit_logs`
(`transfer.<status>`).

## Configuration

All settings are environment variables, read from `.env`. `.env.example` lists every one.
The ones you will touch most:

| Variable | Purpose |
| --- | --- |
| `APP_ENV` | `development`, `test` or `production`. Production disables every simulator |
| `DATABASE_URL` | Runtime database URL (`postgresql+psycopg://...`) |
| `DIRECT_DATABASE_URL` | Used by Alembic when set. Use this for a non-pooled connection |
| `JWT_SECRET` | Signs access tokens. At least 32 bytes |
| `PII_ENCRYPTION_KEY` | Fernet key that encrypts bank account numbers at rest |
| `CORS_ORIGINS` | JSON list of allowed browser origins |
| `FRONTEND_BASE_URL` | Base URL used in links inside emails (verification, password reset) |
| `BREVO_API_KEY`, `EMAIL_FROM` | Transactional email |
| `DIDIT_*` | KYC provider credentials |
| `PAYMENT_PROVIDER` | `auto`, `simulator` or `paystack` |
| `PAYOUT_FUNDING_MODE` | `simulator` or `verified_funds` (see below) |
| `PAYSTACK_SECRET_KEY` | Paystack secret key (`sk_test_...` for the sandbox) |
| `PAYSTACK_MOCK_TRANSFERS` | Test mode only: fake beneficiary payouts (see below) |
| `RUN_EMBEDDED_WORKER` | Run the background worker inside the API process |

### Payment provider and funding mode

| `PAYMENT_PROVIDER` | Behavior |
| --- | --- |
| `auto` | Simulated payments in development and test, Paystack in production |
| `simulator` | Always simulated. Rejected in production |
| `paystack` | Always Paystack |

`PAYOUT_FUNDING_MODE` decides which salary payments can be split:

- `simulator`: pay-ins created through the admin simulator, and beneficiary payouts run through
  the simulated adapter. Use this for local development and demos.
- `verified_funds`: only pay-ins confirmed by Paystack, and it requires
  `PAYMENT_PROVIDER=paystack`. Beneficiary payouts are sent as Paystack transfers from the
  merchant balance.

The mode is recorded in the database, and the API refuses to start if `.env` disagrees with it.
Keep a separate database per mode.

### Admin test pay-ins

`/api/v1/admin/simulated-pay-ins` sends a test salary to a customer. It exists with the payment
simulator (funding mode `simulator`), and with `PAYMENT_PROVIDER=paystack` only when the key
starts `sk_test_` and `APP_ENV` is not `production`. Everywhere else it answers `404`.

Under Paystack a test pay-in differs from a real one in these ways:

- No money reaches Paystack. PaySplit builds the `charge.success` event itself, signs it with
  its own secret and runs it through the same signature check, parser and ingestion as the
  webhook. Paystack is not asked to verify it.
- The payment's reference starts `paystack:sim_`, its `funding_provenance` is `simulated`, and
  it is recorded with the admin who sent it.
- Everything after the credit is the same: ledger, split job, notification and email, none of
  which say it was a test.
- In a `verified_funds` database the split sends real Paystack test-mode transfers. Those draw
  on the Paystack test balance, which a test pay-in does not top up, and the run and transfer
  are recorded as `provider_verified` like any other payout.
- With a live key or in production, test salary is no longer split, and the worker refuses
  every Paystack payout (`TEST_FUNDS_NOT_PAYABLE`, the money returns to the salary account) of a
  user who was ever sent a test pay-in. Balances are not tracked per pay-in, so this includes
  that user's real salary and never expires. Use a new database for live money.

### Transfers held for approval

If Paystack answers `otp` ("Confirm transfers before sending" is on), the transfer has not failed:
Paystack still holds it. The payout stays `processing`, its amount stays reserved, it is looked up
again about every five minutes and no retry is offered. The split run item has `reason`
`awaiting_provider_approval` and the transaction detail's `status_note` says it is waiting for
approval. The money is released only when Paystack reports the transfer failed or reversed. There
is no timeout and no manual release.

If Paystack reports `success` for a transfer that PaySplit already marked `failed`, no money moves.
It is written to the error log and to the audit log as `transfer.success_after_failure` for
someone to check, in particular whether a retry paid the beneficiary a second time.

### Mock payouts (test mode)

A Paystack test account may be unable to send transfers (for example when transfer OTP cannot be
turned off). `PAYSTACK_MOCK_TRANSFERS=true` fakes only the send to the beneficiary, in
`verified_funds` mode:

- Pay-ins stay real: test virtual account, signed webhook and transaction verification.
- The worker marks each payout `success` without calling Paystack and debits the ledger. The
  Paystack balance does not change and no money reaches a bank account.
- Faked payouts have a `provider_transfer_id` starting `mock_`, shown as the provider reference
  in the transaction detail.
- Payouts still `pending` or `processing` when it is turned on are also marked `success`. One that
  Paystack had already accepted keeps its real id.

It is off by default, and startup fails if it is on with a key that is not `sk_test_` or with
`APP_ENV=production`. Set it wherever the worker runs: in the API's environment with the embedded
worker, or in the environment of `python -m paysplit.worker`. Payouts that already failed are not
resent automatically; use `POST /api/v1/splits/{execution_id}/retry-failed`. A retry skips
payouts whose split rule has been deleted.

## Running in the sandbox

With the defaults (`APP_ENV=development`, `PAYMENT_PROVIDER=auto`,
`PAYOUT_FUNDING_MODE=simulator`) you can exercise the whole flow without moving real money:

1. Register and verify the email address.
2. Start KYC with a BVN or NIN and a JPEG or PNG selfie of at most 2 MB. Didit matches the selfie
   to the photo on the identity record and confirms the name, and the liveness check runs on the
   same selfie. Approval opens the salary account (`POST /api/v1/salary-account` also does).
3. Create a wallet and a beneficiary. With these defaults the payment simulator accepts any
   10-digit account number for the banks it lists. `PAYMENT_PROVIDER=paystack` with a test key
   outside production does the same without a live lookup, because test keys allow only a few
   a day.
4. Create split rules.
5. As an admin, create a simulated pay-in for the user's virtual account
   (`POST /api/v1/admin/simulated-pay-ins`).
6. Preview and run the split (`POST /api/v1/splits/preview`, then `/run-now`).

There is no admin signup. See [Admin accounts](#admin-accounts).

## Salary account setup

A verification that becomes `approved` queues a `provision_salary_account` job, so the worker
opens the account without a request from the user. A failed attempt is retried with a growing
delay, up to `WORKER_MAX_ATTEMPTS`. `POST /api/v1/salary-account` does the same on demand and
stays the way to set up an account for a user approved before the job existed.

`GET /api/v1/salary-account` returns `retry_allowed: true` when a new `POST` will try again: the
last attempt `failed`, or the account has been `pending` for 10 minutes. A retry cannot open a
second Paystack account, because the adapter reads back an assigned account before assigning
one. A `pending` account whose number already belongs to another user is not retried; it needs
support.

## One run per salary payment

Each salary payment is split on its own, oldest first. A fixed rule applies once per payment and a
percentage rule takes a share of that payment. Daily and monthly limits add up across the runs.

- The automatic split triggered by a pay-in also splits any older or newer payments still waiting,
  one run each.
- Run Now splits one payment per confirmation. `POST /splits/preview` shows the oldest unsplit one
  (`salary_paid_at`) and how many more wait after it (`waiting_payment_count`). Naming a newer
  payment returns `409 OLDER_PAYMENT_FIRST`.
- Runs recorded earlier that covered several payments together stay as they were, with
  `payment_count` above 1.

## Catching up on waiting salary

Salary that arrived before KYC approval or before a rule was active, or whose automatic split was
deferred, is split without a pay-in or Run Now. The worker's periodic check queues one job per
such user, which splits every waiting payment of theirs, oldest first, with the rules active at
that moment. This starts within `RECONCILIATION_INTERVAL_SECONDS` of the user becoming eligible,
so activating the first rule is enough to start it. Waiting salary has no age limit.

- No job is queued while the user already has a split job pending or running.
- If a payment is still unsplit after its job (for example Paystack payouts are not configured),
  the next one waits `WORKER_JOB_LEASE_SECONDS`, doubling each time up to a day.
- Each queued job is written to `audit_logs` (`reconciliation.split_queued`).

## Rules that are not paid

Rules run in priority order. A rule that cannot be paid is skipped and the others still run. The
item's `reason` is `insufficient_funds`, `per_transfer_limit`, `daily_limit`, `monthly_limit`,
`destination_unavailable` or `zero_amount`. Preview and Run Now give the same result.

A salary split that can pay no rule is still recorded, with status `failed` and every item
`skipped`. The money stays in the salary account and can be split later as leftover balance. The
owner gets a `split_skipped` notification, or `split_partial` when only some rules were skipped. A run
whose rules are all paid gets `split_completed`, once the last payout succeeds.

## Rule limits and removed destinations

Active percentage rules cannot add up to more than 100%. Activating, resuming or editing a rule
that would raise the total above that returns `409 RULES_OVER_ALLOCATED`. Fixed amounts are not
counted. Rules already above 100% keep running in priority order; the owner can lower, pause or
delete them, and the dashboard shows a `rules_over_allocated` prompt until the total fits.

Removing a wallet or beneficiary pauses its active rule. The dashboard shows
`review_paused_rules` until the rule is deleted or pointed somewhere else. Migration
`0020_security_cleanup` pauses rules that already point at a removed destination.

## Splitting the leftover balance

`POST /splits/preview` with `{}` plans the oldest unsplit salary. When there is none, it plans over the
current salary-account balance instead and returns `source: "balance"`, `salary_payment_id: null`
and a `plan_token`. Percentage rules take a share of that balance and fixed rules are capped by
it. Money reserved for pending payouts has already left the balance, so it is not included.

Confirm with `POST /splits/run-now`, an `Idempotency-Key` and
`{"plan_token": "<from the preview>", "confirm": true}`. Beneficiaries are paid.

- The token covers the balance, every movement on the salary account, the active rules and the
  beneficiaries' bank details. If any of them changed, or new salary arrived, the call returns
  `409 PREVIEW_STALE` and nothing moves. Preview again.
- Repeating a request with the same key and token returns the same run. The same key with another
  token returns `409 IDEMPOTENCY_CONFLICT`.
- KYC, account and per-transfer, daily and monthly limits are checked as for a salary split. A
  balance run that can pay no rule is refused with `NO_ALLOCATIONS` and nothing is recorded.
- Only a confirmed run does this. Automatic splitting still acts on incoming salary only.

## Admin accounts

The admin role is granted only from the command line, never through the API:

```bash
uv run python -m paysplit.admin you@example.com
```

- For a new email address it asks for a first name, last name and password (typed twice, not
  shown), then creates a verified admin. The registration password rules apply.
- For an existing account it promotes the user and leaves the password unchanged. It refuses
  accounts that are suspended, disabled or have not verified their email address.

It writes to `DATABASE_URL` (from the environment, else `.env`) and prints the database name and
host first, so check that line. The other required settings must be present, as for the API. Each
change is recorded in `audit_logs`.

## API overview

Everything is under `/api/v1`. Authenticated routes take `Authorization: Bearer <access token>`.
Errors use one envelope: `{"error": {"code", "message", "details", "request_id"}}`.
[`openapi.json`](openapi.json) lists the codes of each route.

| Group | Routes |
| --- | --- |
| Auth | `POST /auth/register`, `/auth/verify-email`, `/auth/verify-email-otp`, `/auth/resend-verification`, `/auth/login`, `/auth/refresh`, `/auth/logout`, `/auth/forgot-password`, `/auth/reset-password`, `/auth/change-password`, `GET /auth/me` |
| Profile | `GET`, `PATCH /me`, `PUT /me/profile`, `/me/expected-salary-day`, `GET /me/export` |
| KYC | `POST /kyc/start`, `/kyc/submit-code`, `/kyc/liveness`, `GET /kyc/status` |
| Salary account | `POST`, `GET /salary-account`, `GET /salary-account/balance` |
| Dashboard | `GET /dashboard` |
| Wallets | `GET`, `POST /wallets`, `GET`, `PATCH`, `DELETE /wallets/{id}`, `POST /wallets/{id}/move-to-salary` |
| Salary payments and balances | `GET /salary-payments`, `/salary-payments/{id}`, `GET /balances` |
| Banks and beneficiaries | `GET /banks`, `POST /beneficiaries/resolve`, `GET`, `POST /beneficiaries`, `GET`, `PATCH`, `DELETE /beneficiaries/{id}` |
| Rules | `GET`, `POST /rules`, `GET`, `PATCH`, `DELETE /rules/{id}`, `POST /rules/{id}/activate`, `/pause`, `/resume` |
| Splits | `POST /splits/preview`, `POST /splits/run-now`, `GET /splits`, `GET /splits/{id}`, `POST /splits/{id}/retry-failed` |
| Transactions | `GET /transactions`, `/transactions/statement`, `/transactions/{id}`, `/transactions/{id}/receipt` |
| Notifications | `GET /notifications`, `POST /notifications/{id}/read` |
| Webhooks | `POST /webhooks/payments`, `/webhooks/transfers`, `/webhooks/kyc` (signature-verified) |
| Admin | `GET /admin/ping`, `/admin/overview`, `/admin/users`, `/admin/users/{id}`, `/admin/salary-payments`, `/admin/reconciliation`, `/admin/audit-logs`, `/admin/simulated-pay-ins` (not in production) |
| Ops | `GET /health/live`, `GET /health/ready` |

Paystack allows one webhook URL, so point it at `/api/v1/webhooks/payments`. That route settles
`transfer.*` events exactly as `/webhooks/transfers` does: same signature check, same
verified-funds requirement, same deduplication. A transfer reference PaySplit does not know is
acknowledged and ignored.

`GET /transactions` lists every bank transfer attempt, so a failed payout stays visible after a
retry. Names and account numbers are the ones used at the time, and `q` matches descriptions and
references.

`GET /me/export` returns the caller's profile, salary account, wallets and beneficiaries, split
rules and transactions as one JSON download. Account numbers are masked; passwords, tokens and
encrypted values are never included. It needs a verified email, is rate limited, and each export
is written to `audit_logs`.

`GET /dashboard` returns the caller's salary received, allocated, pending payouts, wallet
balances, remaining salary and next expected salary date in integer kobo, from one consistent
database snapshot. Totals are all-time. Failed and reversed payouts are not counted as paid, and
`salary_received = allocated + pending_payouts + remaining_salary - wallet_returned`. It needs a
verified email. It also returns the salary account details, the five newest splits and
transactions, setup `prompts`, `run_now` (what a split preview would offer) and
`salary_awaited_since` (an expected salary date that passed with no salary).

`GET /transactions/statement` (CSV or PDF) carries opening and closing balances of the salary
account and of all wallets for the period, and the money into and out of the salary account.

State-changing money routes (`run-now`, `move-to-salary`) require an `Idempotency-Key` header.
Repeating a request with the same key never repeats the effect.

The admin inspection routes (`users`, `salary-payments`, `audit-logs`) take `limit` (1 to 100) and
`cursor`, and return `{items, next_cursor}`. `users` also takes `q`, `kyc_status`, `status`, `from` and
`to`; `salary-payments` takes `user_id`, `status`, `funding_provenance`, `from` and `to`. Dates are
UTC days, both included. All admin responses, including the simulator's, mask
names (first character of each word), email and account numbers; the inspection routes also mask
phone and identity numbers and IP addresses. Admins act on customers by `id`. Rule and wallet
labels are free text and shown as typed. Every admin read of user data is written to `audit_logs`.

## Known limitations

### Not verified against real services

The tests and the Postman run use a payment simulator, stubbed providers and a local database.

- **Paystack.** The owner reported real test-mode payouts working on 2026-12-10, before the later
  changes to splitting, held transfers, account provisioning and reconciliation. None of those
  has run against Paystack. The list endpoints that reconciliation reads were written without
  access to Paystack's documentation, and account setup retries assume that reading a customer
  back returns an already assigned account.
- **Didit.** The BVN name match, the NIN face match and webhook matching on `vendor_data` have not
  run against Didit. Its documentation does not show a name result for BVN; if none is returned,
  BVN checks stay in review.
- **Brevo.** Delivery and how mail clients render the messages were not checked.
- **Sentry and CI.** Sentry was not tried with a real project, and the GitHub workflow,
  including the secret scan, has not run on the current code.
- **Deployment.** The live URL was not tested and may run an older build. Deploying this code needs
  `alembic upgrade head`.

### Payments and splits

- A transfer Paystack holds for OTP approval and never finalises stays reserved. There is no
  timeout or manual release.
- A late `success` on a failed transfer is only flagged; it does not block "retry failed".
- If Paystack refuses to create a transfer recipient with HTTP 403, the payout stays `processing`
  for about three minutes before it fails, and Paystack's reason is not kept.
- A beneficiary's narration is stored but not sent with the transfer.
- With an `sk_test_` key outside production, account lookup returns a made-up account name.
- A user who was ever sent a Paystack test pay-in cannot be paid with a live key on the same
  database. Use a new database for live money.
- Waiting salary is split as soon as one rule is active, which can be before the user has added
  the rest.
- Reconciliation reports differences on request and never corrects money.

### Identity and accounts

- Identity checks cover Nigeria only (BVN and NIN). Didit results are not polled:
  `action_required` and `reverification_required` arise only from a callback, which the standalone
  checks may never receive. A callback that names the user without the check's reference cannot
  revoke an approval.
- Users approved before accounts were opened automatically get none until they ask for one.
- There is no account closure.

### API

- Rate limits are held in memory per instance. Routes limited before login key on the client
  address, so users behind one proxy may share an allowance.
- Date filters and statement periods are UTC days, not the user's time zone. Timestamps carry the
  database session's UTC offset, which is not forced to `Z`.
- `GET /rules` and `GET /balances` are not paginated.
- Transaction history has no category field or "retrying" status, and there is no per-rule history.
- Salary account numbers are stored unencrypted; beneficiary account numbers are encrypted.
- `mypy` passes on `src/paysplit/core` only; the rest of the code still reports errors.

### Not built

- MFA, notification preferences, monthly summary email, payday reminders, new-login alerts, wallet
  target progress and international identity or payment providers.
- Web screens for reconciliation, admin user detail, salary payments, split history and the statement
  with balances. The web app is kept outside this repository.
- The demo video.

## Postman collection

[`postman/PaySplit.postman_collection.json`](postman/PaySplit.postman_collection.json) walks the API
from registration to admin inspection. It runs offline against its own server,
[`postman/local_server.py`](postman/local_server.py), which uses the payment simulator, a stubbed
Didit and an in-memory outbox instead of Brevo. That server ignores `.env`, accepts only a local
database, and creates and migrates `paysplit_postman` itself. All values are placeholders.

```bash
docker compose up -d postgres              # or any local PostgreSQL with the same credentials
uv run python postman/local_server.py      # port 8765; leave it running

# in another terminal (needs Node.js), or import the file into Postman and run the collection
npx newman run postman/PaySplit.postman_collection.json
```

Run the whole collection in order: later requests use IDs saved by earlier ones. Use
`--database-url` if your local credentials differ.

- Requests marked "local only" (`/_local/...`) read the outbox and promote the admin. They exist
  only on this server, never in the application.
- Not covered: the three `/webhooks/*` routes, which need signed provider callbacks, and real
  Paystack, Didit and Brevo behaviour.

## Testing and code quality

Integration tests run against a real PostgreSQL database and refuse to run against a non-local
host. Point `TEST_DATABASE_URL` at a throwaway database, for example
`postgresql+psycopg://paysplit:paysplit@localhost:5432/paysplit_test`.

Alembic does not read `TEST_DATABASE_URL`, so override both of its URLs when migrating the test
database. Otherwise it migrates the database named in `.env`.

```bash
TEST_DB=postgresql+psycopg://paysplit:paysplit@localhost:5432/paysplit_test
docker compose exec postgres createdb -U paysplit paysplit_test   # once

DATABASE_URL=$TEST_DB DIRECT_DATABASE_URL=$TEST_DB PAYOUT_FUNDING_MODE=simulator \
  uv run alembic upgrade head
export TEST_DATABASE_URL=$TEST_DB DIRECT_DATABASE_URL=
uv run pytest tests/unit
uv run pytest tests/integration tests/security
uv run ruff check .
uv run mypy src/paysplit/core
```

The same steps run in CI (`.github/workflows/ci.yml`).

## Project layout

```text
src/paysplit/
  main.py            Application factory, middleware, router wiring, worker startup
  worker.py          Outbox worker: email, transfer dispatch, reconciliation
  common/            Config, database, errors, security, rate limiting, pagination
  core/              Pure domain logic: allocation engine and shared types
  adapters/          payment (Paystack, simulator), verification (Didit), email (Brevo)
  modules/           auth, users, kyc, collection_accounts, wallets, beneficiaries,
                     rules, splits, salary, ledger, transactions, webhooks, audit
alembic/             Database migrations
tests/               unit, integration, security
webhook_forwarder.py Optional Paystack webhook fan-out
```

Each module follows the same shape: `models.py`, `schemas.py`, `service.py` and `router.py`.
Routers stay thin, services hold the business rules, and provider access goes through the
ports in `adapters/`, so the simulator and the real providers are interchangeable.

## Security notes

- Passwords are hashed with Argon2. Access tokens are short-lived JWTs. Refresh tokens rotate,
  and reuse revokes the whole token family.
- Bank account numbers are encrypted at rest with `PII_ENCRYPTION_KEY`. API responses return
  only a masked value and the last four digits. Losing or changing that key makes stored
  account numbers unreadable.
- Webhooks are verified by signature before any processing, and processed events are
  deduplicated.
- Money moves only through the ledger, in integer kobo, and every ledger posting has an
  idempotency key. `run-now` and `move-to-salary` also require one from the client.
- Login, registration, resend, password and data export routes are rate limited. KYC `start`,
  `submit-code` and `liveness` share one allowance per user (`RATE_LIMIT_KYC_MAX`, default 10 an
  hour). The limiter is in-memory and per instance.
- Password-reset and verification emails are stripped from the job queue once sent or given up on.
- Responses carry HSTS. Request bodies are limited to 1 MiB, or 6 MiB for the KYC selfie routes
  (`413 REQUEST_TOO_LARGE`).
- Sentry is off unless `SENTRY_DSN` is set. Exception messages, request data and local variables
  are not sent.
- A beneficiary's `bank_name` comes from the bank list for its `bank_code`.
- CI scans the git history for secrets with gitleaks.
- Never commit `.env`. It is gitignored.

## Paystack webhook forwarder (optional)


Paystack allows one test and one live webhook URL per business. If you run PaySplit
together with another project that shares the same Paystack key, point that single URL at
`webhook_forwarder.py`. It relays every event, byte for byte, to each project. Each project
still verifies the `x-paystack-signature` itself, so the forwarder never needs your key.

PaySplit does not import the forwarder. Skip it entirely if you run PaySplit alone and
point the Paystack webhook straight at ngrok on port 8000.

### Run it

From the repo root, in a separate terminal (the forwarder listens on port 9000):

```bash
# PaySplit only (default target: http://localhost:8000/api/v1/webhooks/payments)
.venv/bin/python webhook_forwarder.py

# PaySplit plus another project
.venv/bin/python webhook_forwarder.py \
  --target http://localhost:8000/api/v1/webhooks/payments \
  --target http://localhost:8001/<other-project-webhook-path>
```

Targets can also be set once in `.env` (comma-separated). A `--target` flag overrides it:

```
WEBHOOK_FORWARD_TARGETS=http://localhost:8000/api/v1/webhooks/payments,http://localhost:8001/<path>
```

Other options: `--port 9000` and `--host 127.0.0.1`.

### Point Paystack at it

1. Start PaySplit (`uvicorn paysplit.main:create_app --factory --port 8000`) and the other
   project.
2. Start the forwarder as above.
3. Expose it: `ngrok http 9000`. (`ngrok.yml` tunnels port 8000 for PaySplit alone.)
4. In the Paystack dashboard, go to Settings, then API Keys & Webhooks, and set the test
   webhook URL to `https://<ngrok-host>/api/v1/webhooks/payments`.

Check it is up with `curl localhost:9000/health`, which lists the active targets.

### Behavior

- The forwarder answers Paystack with 200 immediately and delivers in the background.
- Each target gets up to 3 attempts. Connection errors and 5xx responses are retried. A 2xx
  or 4xx response is final, so a bad signature is not retried.
- Every project must ignore events it has already handled. PaySplit does this through
  `provider_events`.
- Every project receives every event. PaySplit stores pay-ins for accounts it does not own
  as `unmatched` and credits nobody.
- Logs contain only target URLs and status codes, never event bodies.
- To go back to PaySplit alone, keep the same webhook path and run ngrok on port 8000.
