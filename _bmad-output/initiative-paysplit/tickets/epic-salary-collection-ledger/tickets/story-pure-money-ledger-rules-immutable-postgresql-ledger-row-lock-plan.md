---
title: 'Pure Money/ledger_rules, immutable PostgreSQL ledger, row locks & reversals'
type: feature
ticket: '1'
created: '2026-12-08'
status: built
baseline_revision: '22dc0fdb8105ed194abbec61ba7f1b94c331bbd7'
route: full
route_source: auto
risk: high
review: quick
review_source: pinned
lenses_ran: [quick]
review_loop_iteration: 0
context:
  - _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md
  - docs/PaySplit Backend Master Build Specification for AI Agents.md
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Traces:** E02-REQ-01, E02-REQ-02, E02-REQ-03, E02-REQ-04, E02-REQ-08, INV-1, INV-2, INV-3, INV-4, INV-5, INV-13, OKR-1

**Problem:** PaySplit has no integer-kobo money primitives, posting plan builders, or immutable PostgreSQL double-entry ledger, blocking salary pay-ins, wallet allocations, and beneficiary payouts.

**Approach:** Build pure-Python `Money` and `ledger_rules` in `src/paysplit/core/` alongside a PostgreSQL-backed `ledger` module (`ledger_accounts`, `ledger_transactions`, `ledger_entries`) with DB immutability triggers, `SELECT ... FOR UPDATE` overdraft guards, atomic `cached_balance` updates, `verify_account()`, and linked reversals.

## Boundaries & Constraints

**Always:**
- `INV-1`: Store and calculate all monetary amounts as integer minor units (`kobo`, `int` / `BigInteger`) with explicit `currency` (`NGN`), never `float`.
- `INV-2`: Record every financial movement as a balanced double-entry `ledger_transactions` record whose immutable `ledger_entries` sum to `0` and share one currency.
- `INV-3`: Derive every `salary` and `wallet` balance from `ledger_entries`, updating `cached_balance` atomically in the same DB transaction.
- `INV-4`: Lock debited `ledger_accounts` rows (`SELECT ... FOR UPDATE`) and reject any debit that would reduce a `salary` or `wallet` balance below `0`.
- `INV-5`: Enforce unique `idempotency_key` on `ledger_transactions` at PostgreSQL level; duplicate keys return the existing transaction without writing.
- `INV-13`: Keep `src/paysplit/core/` (`money`, `ledger_rules`) free of FastAPI, SQLAlchemy, Pydantic, and provider SDK imports, verified by `mypy --strict`.

**Never:**
- Implement `PaymentProvider`, `collection_accounts`, `salary_payments`, or pay-in webhooks (owned by `2.2`).
- Implement `wallets` CRUD or endpoints (owned by `3.1`) or split/transfer execution (owned by `4.1`–`4.3`).
- Use floating-point arithmetic, `UPDATE`/`DELETE` on `ledger_transactions` or `ledger_entries`, or hold DB locks across external HTTP calls.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| INV-1 | Float or negative `Money` | `Money(10.5, "NGN")` or `Money(-1, "NGN")` | Rejected at construction | Raise `TypeError` / `ValueError` |
| E02-REQ-01 | Valid balanced posting | `entries=[(-5000, acct_a), (+5000, acct_b)]`, unique `idempotency_key` | Persists 1 `ledger_transactions` + 2 `ledger_entries`; updates `cached_balance` | No error expected |
| E02-REQ-01 | Unbalanced / empty / mixed-currency entries | `SUM(signed_amount) != 0`, `[]`, `amount == 0`, or 2 currencies | Rejected before any DB write | Raise `BadRequestError` / `ValueError` |
| INV-5 | Duplicate `idempotency_key` | Same `idempotency_key` posted twice | Returns original `LedgerTransaction` without inserting new rows or changing balances | No error expected |
| E02-REQ-02 | Mutate or delete ledger rows | `UPDATE` or `DELETE` on `ledger_entries` or `ledger_transactions` | Rejected by PostgreSQL `BEFORE UPDATE OR DELETE` trigger | Raise `sqlalchemy.exc.DBAPIError` |
| E02-REQ-03 | Concurrent full-balance debits | Two threads simultaneously debit `10000` from `salary` account with balance `10000` | `SELECT ... FOR UPDATE` serializes; 1 succeeds (balance `0`), 1 fails (balance stays `0`) | Second raises `BadRequestError` / `ConflictError` (overdraft) |
| E02-REQ-03 | System account debit | Debit `external` or `pending_payout` below `0` | Allowed (system accounts may go negative) | No error expected |
| INV-3 | Cache tampering detection | `cached_balance` altered out-of-band vs `SUM(ledger_entries.signed_amount)` | `verify_account(session, account_id)` returns mismatch (`expected != actual`) | Returns discrepancy result |
| E02-REQ-04 | Linked reversal & double reversal | `reverse_transaction(session, tx_id, key)` then second reversal of same `tx_id` | First posts mirror negated entries linked via `reversed_transaction_id`; original untouched | Second raises `ConflictError` |

</frozen-after-approval>

## Code Map

- `src/paysplit/core/__init__.py` -- Export `Money`, posting plan builders, and pure ledger types (`__all__`).
- `src/paysplit/core/kyc_types.py` -- Existing pure-Python `StrEnum` pattern (`from __future__ import annotations`).
- `src/paysplit/common/db.py` -- `Base`, `TimestampMixin`, sync SQLAlchemy 2.0 session conventions.
- `src/paysplit/common/errors.py` -- `BadRequestError` (400), `ConflictError` (409), `NotFoundError` (404).
- `src/paysplit/modules/audit/models.py` -- Append-only model pattern (`created_at` only, no `TimestampMixin`).
- `alembic/versions/0001_auth_audit_jobs.py` -- PL/pgSQL immutability trigger pattern (`BEFORE UPDATE OR DELETE`, lines 149-163).
- `alembic/versions/0002_profile_kyc_limits.py` -- Current Alembic head (`0002_profile_kyc_limits`).
- `alembic/env.py` -- Model imports (lines 13-17) for `Base.metadata`.
- `tests/conftest.py` -- Model imports (lines 17-25) and `TRUNCATE TABLE ... RESTART IDENTITY CASCADE` (lines 104-108).

## Tasks & Acceptance

**Execution:**
- [x] `src/paysplit/core/money.py` -- Implement frozen `Money(amount_kobo: int, currency: str = "NGN")` value object with strict `int` (non-`bool`, non-`float`), non-negative guards, same-currency `+`/`-`/comparison ops, and `format_ngn()`/`to_dict()` helpers -- enforces `INV-1` and `INV-13` under `mypy --strict`.
- [x] `src/paysplit/core/ledger_rules.py` & `src/paysplit/core/__init__.py` -- Implement `AccountType` (`external`, `pending_payout`, `salary`, `wallet`, `fees`), `PostingEntry`, `PostingPlan`, `validate_posting_entries()`, and pure Section 8.4 posting plan builders (`plan_salary_pay_in`, `plan_wallet_allocation`, `plan_transfer_reserve`, `plan_transfer_settle`, `plan_transfer_reversal`, `plan_wallet_to_salary`, `plan_transfer_fee`, `plan_mirror_reversal`) -- ensures deterministic, zero-sum posting plans for all money events (`E02-REQ-01`, `E02-REQ-04`, `INV-2`).
- [x] `src/paysplit/modules/ledger/models.py` -- Define `LedgerAccount` (`id`, `user_id` nullable for system accounts, `account_type`, `currency`, `cached_balance` `BigInteger`, `TimestampMixin`, unique `(account_type, currency)` for system accounts), `LedgerTransaction` (`id`, `idempotency_key` unique, `event_type`, `reference`, `reversed_transaction_id` unique nullable FK, `metadata_json`, `created_at`), and `LedgerEntry` (`id`, `transaction_id` FK, `account_id` FK, `signed_amount` `BigInteger` != 0, `currency`, `created_at`) -- models `INV-1`–`INV-5`.
- [x] `alembic/versions/0003_ledger_core.py` & `alembic/env.py` -- Add migration creating the three ledger tables, indexes, constraints, and PostgreSQL `BEFORE UPDATE OR DELETE` immutability triggers on `ledger_transactions` and `ledger_entries`; import ledger models in `alembic/env.py` -- enforces `E02-REQ-02`.
- [x] `src/paysplit/modules/ledger/service.py` & `src/paysplit/modules/ledger/__init__.py` -- Implement `get_or_create_system_account`, `create_user_ledger_account`, `get_account_balance`, `post_transaction` (validates via `validate_posting_entries`, returns existing on duplicate `idempotency_key`, locks debited rows in deterministic `account_id` order with `SELECT ... FOR UPDATE`, enforces non-negative balance for `salary`/`wallet`, inserts transaction + entries, updates `cached_balance`), `verify_account` (compares `cached_balance` vs `SUM(signed_amount)`), and `reverse_transaction` (rejects duplicate reversals via `reversed_transaction_id` check/unique constraint, posts mirror counter-transaction) -- satisfies `E02-REQ-01`, `E02-REQ-03`, `E02-REQ-04`.
- [x] `tests/conftest.py`, `tests/unit/test_money_and_ledger_rules.py`, & `tests/integration/test_ledger_core.py` -- Register ledger models and `TRUNCATE` order in `tests/conftest.py`; add unit tests for `Money` and every Section 8.4 `ledger_rules` builder + edge cases; add real-Postgres integration tests covering balanced posting, idempotency replay, immutability trigger failure on `UPDATE`/`DELETE`, two-thread concurrent full-balance debit race (1 success, 1 overdraft rejection), `verify_account` cache-tampering detection, and linked reversal + double-reversal rejection -- satisfies `E02-REQ-08` and `OKR-1`.

**Acceptance Criteria:**
- E02-REQ-01: WHEN `post_transaction` receives balanced same-currency entries with a unique `idempotency_key`, the system shall persist one `LedgerTransaction` and its `LedgerEntry` rows and return the existing transaction without writes on duplicate `idempotency_key`.
- E02-REQ-02: IF any caller executes `UPDATE` or `DELETE` on `ledger_transactions` or `ledger_entries`, THEN PostgreSQL triggers shall reject the statement.
- E02-REQ-03: WHEN debiting `salary` or `wallet` accounts, the system shall lock rows with `SELECT ... FOR UPDATE`, update `cached_balance` atomically, and reject any debit resulting in `< 0`.
- E02-REQ-04: WHEN `reverse_transaction` is called for an unreversed transaction, the system shall post a linked mirror counter-transaction leaving the original untouched, and reject a second reversal.
- E02-REQ-08 / OKR-1: WHEN two concurrent threads debit the full balance of a `salary` account against PostgreSQL, exactly one shall succeed with zero cache drift, and `verify_account` shall detect manual `cached_balance` corruption.

## Implementation Notes

## Plan Change Log

## Review Triage Log

- **Pass 1 (`quick`)**: high=1, medium=0, low=0, false=0, maybe-false=0
  - `src/paysplit/modules/ledger/service.py` (`post_transaction`): **verdict=`high`, route=`patch`** — `create_session_factory` in `src/paysplit/common/db.py` sets `expire_on_commit=False`, and `post_transaction`'s `select(LedgerAccount)...with_for_update()` omits `.execution_options(populate_existing=True)`, so an already-loaded `LedgerAccount` in `session`'s identity map retains a stale `cached_balance` across commits/concurrent updates.

## Design Notes

- **Deterministic lock ordering:** `post_transaction` sorts all debited `account_id`s before issuing `SELECT ... FOR UPDATE` (`ORDER BY id`) to prevent deadlocks when multi-account transfers lock overlapping accounts concurrently.
- **Idempotency race handling:** Check `idempotency_key` before locking, and catch `IntegrityError` on `idempotency_key` (or use a savepoint) so concurrent duplicate calls with the same key return the committed original transaction cleanly.
- **Immutability trigger scope:** `ledger_transactions` and `ledger_entries` get `BEFORE UPDATE OR DELETE` triggers (matching `audit_logs` in `0001_auth_audit_jobs.py`), while `ledger_accounts` remains mutable only for `cached_balance` updates.

## Verification

**Commands:**
- `uv run ruff check .` -- expected: exit 0, 0 lint errors
- `uv run mypy src/paysplit/core` -- expected: exit 0, strict type check passes with 0 errors
- `uv run pytest tests/unit/test_money_and_ledger_rules.py` -- expected: all unit tests pass
- `uv run alembic upgrade head` -- expected: migrates cleanly to `0003_ledger_core`
- `uv run pytest tests/integration/test_ledger_core.py` -- expected: all real-Postgres concurrency, immutability, reversal, and `verify_account` tests pass
