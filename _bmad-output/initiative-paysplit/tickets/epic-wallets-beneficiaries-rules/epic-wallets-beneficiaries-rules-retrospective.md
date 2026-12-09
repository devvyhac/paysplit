---
epic: epic-wallets-beneficiaries-rules
date: 2026-12-09
verdict: accepted-with-open-items
criteria: declared
headless: false
---

# Wallets, Beneficiaries & Split Rules retrospective

## Epic summary

- Wallets and beneficiaries (3.1) is done. Priority Split Rules and expected salary date (3.2) was built at commit `9678d01` and is done. The review used the requested acceptance and frontend handoff scope.
- The 3.1 plan baseline range `3ba8b7d..becaed5` includes interleaved work. The epic review used the original build `d3f32f2`, tracker closure `89894a8`, frontend follow-up `689f380`, and the relevant Flutterwave port and contract changes in `8f55ede` and `018c413`. The inferred 3.2 range is `becaed5..9678d01` and contains its single build commit.
- Tracker trace covers E03-REQ-01 through E03-REQ-06 and maps OKR-3 through OKR-5. Both plans link to their requirements. The declared invariants cover integer money, KYC gating, rule uniqueness, and PII. Sources include the [epic](epic-wallets-beneficiaries-rules.md), [technical design](arch-epic-wallets-beneficiaries-rules/arch-epic-wallets-beneficiaries-rules.md), [contract](arch-epic-wallets-beneficiaries-rules/contract.yaml), both build plans, and the 3.1 story. The earlier review found no standalone 3.2 story. The [3.2 story](tickets/story-priority-split-rules-lifecycle-1-rule-per-destination-expect.md) now records the frontend handoff. Session logs were unavailable for process analysis.

## Findings

- **Architecture and scope.** The new rules service owns mutation and lifecycle. Destination reads reuse its batched summary lookup, and the salary-day write reuses profile storage. The principal service changes remain split by domain. The historical 3.1 plan records Paystack. The earlier test used Flutterwave after `8f55ede` and `018c413`. Commit `6d8786c` supplies the simulator for this release. Accept the historical plan as a record of its build. Keep provider-specific acceptance evidence tied to its adapter and test mode.
- **Execution boundary.** Destination archive/removal and KYC changes can leave a rule configured as active. Execution must recheck eligibility and destination availability. Defer execution to 4.1 and presentation to frontend story 6, as scoped in [the 3.2 plan](tickets/story-priority-split-rules-lifecycle-1-rule-per-destination-expect-plan.md#frontend-handoff) and [frontend story 6](../../../epic-frontend-backend-integration/tickets/story-connect-priority-split-rules.md). Carry the blocked-state contract into the execution design.
- **Wallet removal boundary.** The archive service rejects a nonzero balance or a pending/processing split job for the user. Its pending guard has no item-level lookup yet. Keep the existing conservative guard and use the same wallet/ledger locking contract in 4.1. Source `src/paysplit/modules/wallets/service.py`, `has_pending_wallet_activity` and `archive_wallet`.
- **Frontend handoff.** The 3.2 plan records the contracts and links frontend story 6. The backend story now carries the handoff and links to frontend story 6, which links back. Frontend stories 5 and 6 own the pending browser checks.
- **Verification gap.** The beneficiary CRUD integration test substitutes `FakePaymentProvider`. It verifies the HTTP and persistence contracts but cannot show the configured Flutterwave sandbox resolves the documented account fixture. Defer the direct gateway check to live gateway acceptance. The running API simulator check below provides the release evidence for E03-REQ-02. Source `tests/integration/test_wallets_beneficiaries.py`, `test_banks_and_beneficiaries_crud_with_resolution_and_encryption`.

## Behavior verification

- The running API on port 8000 required bearer authentication (unauthenticated bank list returned `401`). After email verification and login, `GET /api/v1/banks` returned `200` with the four simulator bank codes `044`, `011`, `058`, and `057`. Authenticated `POST /api/v1/beneficiaries/resolve` returned `200` and `Simulated Account 6789` for bank `058` and synthetic account `0123456789`. Bank `999` returned `400 ACCOUNT_RESOLUTION_FAILED` with `retryable: false`.
- The running development PostgreSQL database is at `0008_payment_simulator` (Alembic head). Simulator pay-in submit and replay checks passed on the running development stack. Separately, a disposable PostgreSQL database migrated from empty to `0008_payment_simulator` and all 111 tests passed. The PostgreSQL integration tests cover wallet balances and archive guards, beneficiary masking and encryption, database rule uniqueness, KYC, and expected salary day.
- Earlier Flutterwave acceptance evidence follows.
- A fresh disposable PostgreSQL instance upgraded through `0007_split_rules`. The 34-test run passed with no skips, covering split rules, profile/KYC, wallets and beneficiaries, destination security, and the Flutterwave adapter.
- With the configured Flutterwave test credential, authenticated `GET /api/v1/banks` returned 200 with 598 entries. Authenticated `POST /api/v1/beneficiaries/resolve` returned 502 `PAYMENT_PROVIDER_ERROR` after the upstream timed out. The direct adapter attempt also timed out. The request used the [Flutterwave v3 documented fixture](https://developer.flutterwave.com/api/misc/resolve-account-transfer-details).

## Previous-retro follow-through

The preceding Salary Collection & Ledger epic has no retrospective file in its ticket folder.

## Decision records

No new ADR was proposed. The relevant boundaries are documented in the architecture spine and the epic contract.

## Action items

1. Deferred to live gateway acceptance. The backend payment integration owner will verify authenticated listing and resolution with a supported fixture for the selected gateway. Preserve the prior Flutterwave timeout as historical evidence.
2. Deferred to frontend integration. Stories 5 and 6 retain the browser-to-API checks for destinations, rule lifecycle, and expected salary day.

## Acceptance verdict

**accepted-with-open-items** against the revised declared simulator release criteria. Authenticated HTTP checks establish simulator bank listing and resolution, including actionable failure. The PostgreSQL suite verifies the remaining epic criteria. Live gateway acceptance and the frontend checks remain tracked separately. On 2026-12-09 the Product Owner approved closure of story 3.2 and the epic.

The earlier verdict was **rejected** under the Flutterwave-specific criteria because account resolution timed out through both the authenticated API and direct adapter. That verdict still describes the historical gateway run.

## Open questions

Which supported fixture will establish account resolution for the gateway selected in the deferred integration?
