---
title: "Split Execution & Disbursements"
template: arch-epic
version: 1.1.0
category: delivery
status: final
approval: approved
approved_on: "2026-12-09"
created: "2026-12-09"
updated: "2026-12-09"
sources:
  - _bmad-output/initiative-paysplit/tickets/epic-split-execution-disbursements/epic-split-execution-disbursements.md
  - _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md
  - _bmad-output/initiative-paysplit/tickets/epic-wallets-beneficiaries-rules/arch-epic-wallets-beneficiaries-rules/contract.yaml
  - alembic/versions/0008_payment_simulator.py
  - src/paysplit/modules/salary/simulator_service.py
  - src/paysplit/modules/salary/service.py
  - src/paysplit/adapters/payment/flutterwave.py
  - src/paysplit/worker.py
  - src/paysplit/modules/ledger/service.py
  - src/paysplit/core/ledger_rules.py
  - src/paysplit/modules/kyc/service.py
  - src/paysplit/modules/rules/service.py
  - docs/PaySplit Backend Master Build Specification for AI Agents.md
companions:
  - contract.yaml
---

# Split Execution & Disbursements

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

The [epic](../epic-split-execution-disbursements.md) implements CAP-4 across split planning and execution (E04-REQ-01–03), transfer lifecycle and wallet returns (E04-REQ-04–07), and reconciliation and concurrency proofs (E04-REQ-08–09). It inherits AD-1–6 and AD-8 from the [architecture spine](../../../arch-spine-paysplit/arch-spine-paysplit.md#invariants-and-decisions). Both prerequisite epics, Salary Collection & Ledger Core and Wallets, Beneficiaries & Split Rules, are marked done. PostgreSQL is the authority for balances, execution claims and queued work. Flutterwave runs behind the payment port.

The release gates cover zero-sum ledger postings and no negative user balances (OKR-1), zero duplicate executions or payouts under retry and concurrency (OKR-2), live sandbox transfers (OKR-3), and backend eligibility with audit records (OKR-4).

## Codebase grounding

- `simulator_service.deliver_pay_in` creates a trusted confirmed NGN event with provider `simulator` after checking the scheduled request and collection account. Shared event ingestion deduplicates it. `salary.service.process_pay_in_webhook` persists a `credited` salary payment, links its posted salary credit and enqueues `execute_split` under the persisted key `split:<payment_id>`. Consume existing queued jobs and reload authoritative data by payment ID. The wallet archive guard reads the job’s `user_id`.
- `worker._claim_next_job` already claims recognized jobs with PostgreSQL row locks and SKIP LOCKED. Its registered types currently omit `execute_split`. Add the handler and dispatch in 4.1. Extend lease recovery and sweep scheduling in 4.3.
- `ledger.service.post_transaction` and `post_plan` provide balanced postings, stable account locking, idempotency, and cache updates within the caller’s transaction. Wallet archive locks the wallet row before its ledger account.
- `kyc.service.assert_kyc_approved` checks account status and current verification. `assert_can_disburse` also enforces tier caps when supplied the amount and committed daily/monthly totals. Use both deliberately and make limit reads part of the locked execution.
- The [E03 rule contract](../../epic-wallets-beneficiaries-rules/arch-epic-wallets-beneficiaries-rules/contract.yaml) and `rules.service` preserve one non-deleted rule per destination, even when paused or draft. The execution snapshot includes active rules only. The service stores active, paused, draft and soft-deleted rules. A rule can remain configured active after a destination is removed or KYC changes. Rule priority uses creation time and UUID as tie breakers. Salary-day configuration is informational.

## Story seam contracts

| Owner | Public or shared boundary | Result |
| --- | --- | --- |
| 4.1 | `plan_split(base_amount, available_amount, rules)` | Ordered decisions and remainder. The planner uses positive integer kobo and basis points. |
| 4.1 | `POST /api/v1/splits/preview` | Bearer auth and verified email. Accept `salary_payment_id`. Return advisory items, amounts and reasons with no writes, including readiness blockers. |
| 4.1 | `POST /api/v1/splits/run-now` | Same auth, explicit `confirm: true`, and `Idempotency-Key`. Return 200 with the committed execution and item statuses. |
| 4.1 | Shared execution service called by HTTP and jobs | Take payment ID and trigger. Use owner ID for HTTP scoping. Return the created or existing execution, or a classified blocked result. |
| 4.2 | Reserve and dispatch a beneficiary item | Create transfer and pending-payout reservation inside the execution transaction. Dispatch only after commit via durable job. |
| 4.2 | Apply transfer outcome | Resolve by stable reference. Record a single settlement or compensating posting and recompute execution status. |
| 4.3 | Sweep and reconcile | Reuse existing execution and transfer outcome services. Report stale jobs, unresolved provider references, and discrepancies. |

[Contract fields and errors](contract.yaml) supplement the table. Use one item result schema for preview and run. Omit persisted IDs from preview. Clients use the run response as the committed outcome because available funds and eligibility can change after preview.

Use 401 for unauthenticated calls, 403 for verified-email, account, KYC or tier gates, 404 for unknown and foreign payments, and 422 for request validation. Use `BENEFICIARY_RESERVATION_UNAVAILABLE` (409) when a plan needs 4.2. Use 409 for an already executed payment with a different manual key, key reuse with a different payment, an unconfirmed payment, or no executable allocation. Repeating the matching successful key returns the original execution. An automatic replay succeeds as a no-op.

## Data schema and migrations

Start 4.1 from the verified repository head `0008_payment_simulator`. Add persisted, server-assigned funding provenance to salary payments. Backfill known simulator and legacy Flutterwave synthetic rows as simulated. Classify unverifiable historical rows as unknown. In 4.1 add `split_executions` with UUID, owner, unique salary payment FK, trigger, status, NGN, funding provenance, base/available/remainder kobo, timestamps and optional manual key scoped unique by user. Store successful manual key bindings in the same transaction. Add `split_execution_items` with execution FK, stable ordinal, rule and destination IDs, immutable rule/destination snapshots, requested/available/allocated kobo, status, reason and optional wallet ledger transaction FK. Index execution history by owner and creation date. Keep snapshots free of raw bank identifiers.

In 4.2 add transfers with unique item ID and stable merchant reference, provider and funding provenance, optional provider transfer ID, encrypted routing snapshot, amount, currency and status. Persist reservation, settlement, release and post-success reversal links separately. Keep reservation and first success timestamps for accounting. Record each provider attempt and its sanitized outcome. Reuse provider event dedupe and job tables. In 4.3 index due jobs by type/status/run_at and key transfer sweeps by processing age. Keep migrations additive for queued pay-ins. Roll back application code with financial records intact.

## Component and state flows

```mermaid
flowchart TD
    A[Confirmed pay-in and posted salary credit] --> J[Execute split job]
    M[Confirmed Run Now] --> S[Shared execution transaction]
    J --> S
    S --> G{Payment, destinations and eligibility}
    G -->|Blocked or no executable allocation| B[Leave payment unexecuted for a later run]
    G -->|Eligible| P[Plan with locked salary balance]
    P --> W[Persist snapshots and wallet ledger postings]
    P --> T[4.2 links reservation and transfer work]
    W --> C[Commit]
    T --> C
    C --> D[4.2 dispatch and 4.3 recovery]
```

### Plan and execute

The pure planner takes the original credited amount, the available amount and normalized active rules with destination eligibility. Sort by ascending `(priority, created_at, id)`. A fixed rule requests its kobo amount. A percentage rule requests `base_amount_kobo * basis_points // 10_000`. Skip unavailable destinations, zero requests and insufficient funds in that order. A skip preserves the current remainder. A successful decision deducts its full request from the remainder. The planner returns ordered decisions and the final remainder with no I/O, clock or provider dependency.

Preview reads the credited payment and its linked posting, balance, active rules, destinations and eligibility from one consistent database snapshot. Scope the payment by authenticated owner. Return 409 for an existing execution or an unconfirmed payment. Include the proposed allocations and any KYC, tier, no-allocation or reservation-readiness blockers in the 200 response. Preview creates no execution, ledger posting, audit, key binding or job.

Automatic jobs and manual Run Now share the same transaction. Lock the payment and check the execution and key before applying current gates to a new commitment. Reload the owner under its row lock. Read one ordered rule snapshot, lock destinations in stable order, then lock all ledger accounts by ID. Revalidate destinations and use `min(credited amount, posted salary balance)` for available funds. Use the linked credit and persisted owner, currency and provenance as authority. The job payload carries lookup and routing hints. Check current account status and KYC using `assert_kyc_approved`. Enforce tier caps before posting.

If any beneficiary allocation is positive and 4.2 reservation is unavailable, block the whole 4.1 execution. Persist no execution, item, manual key binding or wallet posting. Record a durable worker deferral with bounded backoff. Wallet-only plans can commit, including plans whose beneficiary rules were skipped. Once 4.2 is available, retry through the same service and replan against current inputs. If zero rules allocate, leave the payment unexecuted. Recheck payments blocked by eligibility or missing rules through an explicit Run Now or the 4.3 sweep.

Commit execution, immutable item snapshots, wallet postings, beneficiary reserves and dispatch jobs where supported, and successful execution audit together. Use the item ID for wallet posting idempotency. Use existing ledger plans and the caller-owned transaction. A posting error rolls back all financial effects and claims. After commit, automatic replay completes as a no-op, and a matching manual replay returns the existing execution identity with its current statuses. Handle unique-key races by rereading the winner after rollback. For completed or dead-letter jobs, 4.3 may rearm the original unique job only if the payment remains eligible and unexecuted.

### Tier limits

Apply the existing per-transfer cap to each positive wallet allocation, each beneficiary payout, and each enabled wallet-to-salary movement. Use one combined daily and monthly budget per user and funding database, with calendar windows in Africa/Lagos.

For each window, calculate cap usage as committed wallet allocations and wallet-to-salary postings in the window, plus first successful beneficiary settlements in the window, plus all outstanding beneficiary reserves regardless of reservation age. Count each obligation once. A settlement atomically converts a reserve into committed spend. Definitive failure releases the reserve. A post-success reversal returns funds but leaves the original gross success counted for its settlement windows. Skipped items and blocked runs consume no allowance.

Serialize cap reads and all changes to counted state on the same owner row. Sample one UTC instant after acquiring the lock and derive both local windows as half-open timestamp ranges. For each planned positive item, call `assert_can_disburse` with the current usage plus earlier planned amounts. Use `split_execution` for wallet allocation and `beneficiary_payout` for beneficiary reservation. Reject the whole run on cap failure. At first dispatch, recheck current active/KYC eligibility and funding mode. The existing reserve already accounts for limit usage. If eligibility was revoked before dispatch, release the reserve as a definitive pre-send failure. After submission may have occurred, continue verification and settlement regardless of current eligibility.

### Funding provenance and isolation

Classify funding on the trusted ingestion path using `simulated`, `provider_verified` or `unknown`. The admin simulator emits provider `simulator`. Legacy Flutterwave synthetic callbacks use provider `flutterwave` with references beginning `flutterwave:sim_`. Mark both synthetic paths as simulated and retain that classification on the payment, ledger credit metadata, execution and transfer record. Derive provenance from server-controlled verification results. Never accept a client or job claim of verified funds.

Bind each deployment to a dedicated PostgreSQL database and database role with an immutable database-side funding mode. In simulator mode, allow internal wallet allocations and mock transfers only. Give the deployment no real payout credentials. The verified-funds database must start clean, with no imported simulator or legacy pooled balances, and reject simulated or unknown pay-ins. Disable both synthetic ingestion paths there. Use separate credentials, queue consumers, wallet/salary/system accounts and connection settings for each database. Block application startup on a funding mode mismatch and block new reserve and submit operations on any provenance mismatch. Provider filtering cannot make a pooled salary balance safe. A simulator-to-verified migration never carries salary or wallet balances across.

### Submit, settle and reconcile

Extend the payment port with `transfer` and `verify_transfer`. Commit the reservation and dispatch job first. Claim the transfer, persist a processing attempt before network I/O, then submit using the stable merchant reference. A crash after the claim, timeout, 5xx or ambiguous response keeps processing and schedules verification. Verify by the stable reference, using the provider transfer ID when available. Retry a submission only with the same reference and a provider-backed guarantee against duplicate execution. Otherwise continue verification and surface unresolved cases for reconciliation. A weak not-found response does not release funds.

Authenticate transfer callbacks, durably deduplicate events, and obtain authoritative provider evidence before settlement. Match provider/environment, merchant reference, amount and currency. Share one outcome applicator across webhook and polling. Lock the owner, execution and transfer before affected ledger accounts. Recompute item and execution state in the same commit.

| Outcome | Status and posting |
| --- | --- |
| New reservation | `pending`. Post salary → pending payout. |
| Submission claimed or ambiguous | `processing`. Keep the reserve. |
| Verified success | `success`. Post pending payout → external. |
| Definitive failure or safe pre-send cancellation | `failed`. Post pending payout → salary. |
| Verified reversal of an unsettled transfer | `reversed`. Post pending payout → salary. |
| Verified reversal after success | `reversed`. Post external → salary. |

Use separate idempotency keys for reserve, settlement, release and post-success reversal. Replays are no-ops. A terminal conflict or identity mismatch goes to reconciliation. Accept `success → reversed` only with verified reversal evidence. Derive execution status from all items. Any pending item yields `pending`. All-success yields `successful`. Success mixed with other terminal outcomes yields `partially_completed`. A terminal execution with no success yields `failed`. Successful totals exclude reserves and reversed items.

Story 4.3 sweeps due and expired job leases, eligible credited payments with no execution, and stale processing references. Fence lease completion by claim generation. Requeue through stable job identities with bounded batches and retry backoff. Reconciliation compares ledger-entry sums to account caches and transaction zero sums, open transfer amounts to pending-payout entries, and provider evidence to local references, amounts, currencies and terminal states. Emit a deduplicated finding with source identifiers, expected and observed values and first/last seen timestamps. Recover only through the same execution and outcome services. Reconciliation never edits ledger entries or infers failure from age.

## Invariants and decisions

### AD-14 — One execution per payment

- **Binds:** INV-5, INV-8, OKR-2, OKR-4.
- **Prevents:** Duplicate spending by pay-in replay, worker retry and parallel Run Now.
- **Rule:** The shared service serializes by payment ID. PostgreSQL enforces a unique execution per payment. The manual key protects request replay within the owner.
- **Verification:** Ten simultaneous mixed triggers commit one execution and one posting per allocated wallet item. Verify rollback and post-commit replay.

### AD-15 — Plan against posted funds

- **Binds:** INV-1–4, INV-10–12, OKR-1.
- **Prevents:** Rounding drift, partial rule fills and overspending.
- **Rule:** Compute requests from the original confirmed salary. Allocate against the locked capped available balance. Post the snapshot and financial effects together.
- **Verification:** Property-test balance conservation, deterministic ties, rounding, exact fit and skip-and-continue. Concurrent payments must leave all user accounts nonnegative and every posting zero-sum.

### AD-16 — Reserve before dispatch

- **Binds:** INV-2, INV-5–8, INV-13, OKR-1–4.
- **Prevents:** Double spending during provider ambiguity and duplicate payouts during recovery.
- **Rule:** Commit a durable reserve and stable reference before provider I/O. Verify uncertain transfers by reference before attempting another submission.
- **Verification:** Sandbox success and timeout recovery use one payout. Duplicate notifications yield one settlement. Reconciliation detects seeded ledger and provider mismatches.

## Spine impact and deferred

| Story | Acceptance evidence |
| --- | --- |
| 4.1 | Deliver a scheduled simulator pay-in into disposable PostgreSQL. Verify the linked credit and queued split. Race ten automatic/manual requests and assert one execution and one posting per allocated wallet. From the browser, preview an owned unexecuted payment without writes, then confirm Run Now and verify the response and wallet balance after reload. Verify mixed-plan deferral preserves the salary and posts zero wallet credits. |
| 4.2 | Verify real Flutterwave sandbox submission from a separate verified-funds database. Exercise timeout, crash before acknowledgement, duplicate callback, reversal after success and concurrent tier admission. An outstanding reserve crosses the Lagos window boundary, success replaces its usage once, and failure releases it. Try both synthetic provenance paths and verify zero real payout calls. |
| 4.3 | Run two workers against the same batch. Verify lease expiry recovery, pickup after KYC approval, and detection of seeded account cache, reserve and provider mismatches without direct ledger edits. |


The [parent spine Contract index](../../../arch-spine-paysplit/arch-spine-paysplit.md#contract-index) registers the [API, job and transfer contract](contract.yaml). The design inherits existing infrastructure. Story 4.3 owns durable periodic recovery and discrepancy reports. E05 owns execution history and customer read models. E06 owns administrative reconciliation routes.

## Open questions

- **4.2 release check.** Prove Flutterwave sandbox submit and reference-based recovery. Keep ambiguous cases in verification until the adapter demonstrates a safe retry guarantee.
- **P1 wallet-to-salary.** The existing ledger planner supports a same-database internal move with no provider operation. If the product owner enables the feature, use verified-email bearer auth, current KYC, tier and wallet balance checks, and a user-scoped idempotency key bound to wallet and amount. Keep the route disabled until that decision.
