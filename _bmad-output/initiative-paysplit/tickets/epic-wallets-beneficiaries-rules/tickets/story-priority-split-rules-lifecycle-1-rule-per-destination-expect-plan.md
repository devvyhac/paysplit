---
title: Priority Split Rules and expected salary date
type: feature
ticket: 2
created: '2026-12-09'
status: built
baseline_revision: becaed51626450eec35d05e5d6db293e8502f36c
route: full
route_source: auto
risk: medium
review: quick
review_source: pinned
lenses_ran: [quick]
review_loop_iteration: 0
context:
  - _bmad-output/initiative-paysplit/tickets/epic-wallets-beneficiaries-rules/arch-epic-wallets-beneficiaries-rules/contract.yaml
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Traces** — E03-REQ-04, E03-REQ-05, E03-REQ-06, INV-1, INV-8, INV-9, OKR-3, OKR-4, OKR-5.

**Problem** — Users can configure destinations but lack persisted split rules and a computed expected salary date.

**Approach** — Expose owner-scoped rule APIs and an informational salary-day API. Record the contracts for frontend integration.

## Boundaries & Constraints

**Always** — INV-1 uses positive integer kobo or integer basis points. INV-8 requires backend KYC approval for activation and resume. INV-9 permits one non-deleted rule per destination.

**Never** — Trigger payouts, enqueue split jobs, or enforce execution-time transaction limits here. E04 owns split execution.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|---|---|---|---|---|
| E03-REQ-04, INV-1 | Save or edit rule | Owned live destination, priority 1–10, positive fixed kobo or 1–10000 bps | Create returns 201 draft. Edit returns 200 with persisted values | 422 on invalid fields or mismatched destination type |
| INV-9 | Duplicate destination | Existing draft, active, or paused rule | Database rejects duplicate, including concurrent requests | 409 RULE_ALREADY_EXISTS_FOR_DESTINATION with existing rule ID |
| OKR-4 | Ownership | Foreign or missing rule or destination | Data stays private | Owner-scoped 404 |
| E03-REQ-05, INV-8 | Activate or resume | Draft or paused rule and approved KYC | 200 active | 403 KYC_REQUIRED when ineligible. 409 INVALID_RULE_TRANSITION for wrong source state |
| E03-REQ-05 | Pause or delete | Active rule for pause. Any live rule for deletion | 200 paused or soft-deleted. Deleted row frees destination for replacement | 409 for invalid pause. Deleted rules are absent from reads |
| E03-REQ-06 | Set salary day | Day 31 in February | 200 with stored day and February 28 or 29 when still upcoming. After that date, compute March 31 | 422 for invalid day |

</frozen-after-approval>

## Code Map

- `alembic/versions/0006_flutterwave.py` is the current head. Wallet and beneficiary tables already exist.
- `src/paysplit/modules/wallets/service.py` and `src/paysplit/modules/beneficiaries/service.py` currently return null `existing_rule`. Reuse `ExistingRuleSummary` from `src/paysplit/common/pagination.py`.
- `src/paysplit/modules/kyc/service.py` provides `assert_kyc_approved`. Follow the destination routers for auth and error envelopes and their services for audit records.
- `src/paysplit/modules/users/{models,router,schemas,service}.py` already store salary day in the profile. `frontend/src/pages/ProfileSettingsPage.tsx` saves it through the existing profile API.
- `frontend/src/pages/SplitRulesPage.tsx` backs `/split-rules`. The destination screens need linked rule metadata.

## Tasks & Acceptance

**Execution**

- [x] `src/paysplit/modules/rules/models.py`, `alembic/versions/0007_split_rules.py`, `alembic/env.py`, `tests/conftest.py` — Add and register the rules model and migration with destination XOR, value, priority, lifecycle, and PostgreSQL partial unique constraints.
- [x] `src/paysplit/modules/rules/{schemas,service,router}.py`, `src/paysplit/main.py` — Expose CRUD and explicit lifecycle transitions. Lock mutations, audit in the same transaction, validate live owned destinations, order by priority with stable ties, and map named uniqueness violations after rollback.
- [x] `src/paysplit/modules/{wallets,beneficiaries}/service.py` — Populate linked rule summaries in destination reads, batching list lookups.
- [x] `src/paysplit/modules/users/{router,schemas,service}.py` — Add verified-email salary-day PUT. Reuse profile storage and audit conventions. Compute the next date using the Lagos calendar and month-end clamping.
- [x] `tests/integration/test_split_rules.py`, `tests/integration/test_profile_kyc_flows.py` — Verify the matrix, DB uniqueness, transactional audits, and the salary-day month and year boundaries.
- [x] This plan and `_bmad-output/epic-frontend-backend-integration/tickets/` — Record frontend handoff and link the wiring story with its browser acceptance check before backend completion.

**Acceptance Criteria**

- OKR-4 / E03-REQ-05 — WHEN a rule mutation succeeds, the database shall contain an audit entry for that mutation.
- OKR-5 / E03-REQ-04 — WHEN a client reads a destination with a live rule, the destination shall identify the rule and its status.
- OKR-5 — WHEN OpenAPI is generated, it shall describe rule and salary-day operations with typed schemas.
- OKR-3 / E03-REQ-05 — WHEN a rule is configured against a destination created by the existing wallet or beneficiary API, the rule shall persist without contacting the payment provider.
- E03-REQ-06 — WHEN a user changes the salary day, the system shall persist the profile preference without creating jobs or ledger entries.

## Implementation Notes

- The salary-day PUT updates an existing profile. A user without a profile receives `422 PROFILE_REQUIRED`, matching the prerequisite convention used by KYC. An expected date that falls today stays upcoming.
- A destination that has been archived or removed returns an owner-scoped 404 when a rule is created, edited, activated, or resumed against it. The owner can still pause or delete a rule linked to a destination that has since been removed.
- The migration upgraded the disposable PostgreSQL database from `0006_flutterwave` to `0007_split_rules`. The independent `alembic check` flagged the existing duplicate `user_profiles_user_id_key` constraint from revision `0002_profile_kyc_limits`.

## Plan Change Log

## Review Triage Log

Quick review verified four backend findings and one frontend handoff gap.

- Medium, patched — Documented the actual error envelope in OpenAPI for rule and salary-day routes and verified the schema.
- Medium, frontend follow-up — The rule status describes persisted configuration. Frontend story 6 now requires a separate blocked indicator using current KYC and destination reads, with a browser acceptance check.
- Medium, patched — PATCH checks the target under the destination lock before flushing, avoiding unique-index deadlocks during opposing moves. PostgreSQL remains the final uniqueness guard.
- Low, patched — Reject NUL characters in rule names as validation errors.
- Low, patched — Activation and resume expose the architecture contract’s `rule_activation` action in KYC errors.

## Design Notes

Use one transition path for activation, pause, and resume. Keep each destination's existing DTO conversion and share the rule-summary query. Treat a date that falls today as upcoming.

## Verification

- `uv run pytest -q tests/integration/test_split_rules.py tests/integration/test_profile_kyc_flows.py tests/integration/test_wallets_beneficiaries.py tests/security/test_destination_security.py` — All checks pass against PostgreSQL without skips.
- `uv run alembic upgrade head` against a disposable PostgreSQL database — Existing schema upgrades and the rules constraints are installed.
- `uv run ruff check` on changed Python paths — No lint violations.


## Frontend handoff

- **Split Rules (`/split-rules`).** Use bearer-authenticated `GET /api/v1/rules` and `GET /api/v1/rules/{id}` for owner-scoped reads. The list is an array ordered by priority (1 first), creation time, and ID. Verified-email users can create drafts with `POST /api/v1/rules` (`201`), change configuration with `PATCH /api/v1/rules/{id}` (`200`), and soft-delete with `DELETE /api/v1/rules/{id}` (`200`, status `deleted`). Creation requires `name`, `destination_type`, the matching `wallet_id` or `beneficiary_id`, `method`, integer `value` (positive kobo for `fixed` or 1–10000 basis points for `percentage`), and integer `priority` (1–10). PATCH accepts partial fields. When changing destination type, send `null` for the old ID.
- **Lifecycle.** Send verified-email `POST /api/v1/rules/{id}/activate`, `/pause`, or `/resume`. Successful responses return `200` with the updated rule. Handle `403 EMAIL_NOT_VERIFIED`, `403 KYC_REQUIRED` for activate/resume, owner-scoped `404 SPLIT_RULE_NOT_FOUND`, `404 WALLET_NOT_FOUND` or `404 BENEFICIARY_NOT_FOUND` for a missing/foreign/inactive destination, `422 VALIDATION_ERROR`, `409 INVALID_RULE_TRANSITION`, and `409 RULE_ALREADY_EXISTS_FOR_DESTINATION` with `error.details.existing_rule_id`.
- **Readiness.** A configured `active` status persists through KYC or destination changes. Frontend story 6 tracks the blocked indicator using current KYC and destination reads.
- **Destinations and detail (`/destinations`, `/destinations/wallet/:id`, `/destinations/beneficiary/:id`).** Wallet and beneficiary GETs return `existing_rule: {id, status}` for a draft, active, or paused rule and `null` after deletion.
- **Profile Settings (`/profile`).** Replace the salary-day save with verified-email `PUT /api/v1/me/expected-salary-day` and integer `expected_salary_day` (1–31). A `200` returns the stored day and `next_expected_salary_date` as `YYYY-MM-DD` using Lagos calendar days. Handle `422 VALIDATION_ERROR` or `422 PROFILE_REQUIRED` if the user's profile is missing. The date is informational.
- **Browser-to-API check.** Sign in with a verified account, create a wallet, save a rule, and reload wallet detail to confirm the API's draft rule ID and status appear. Attempt a duplicate, confirm the UI handles `409` and follows the existing ID, then test the KYC gate and the activate/pause/resume/delete cycle. Save day 31 in Profile Settings and confirm the displayed date matches the PUT response. Browser verification is pending [frontend integration story 6](../../../../epic-frontend-backend-integration/tickets/story-connect-priority-split-rules.md), which wires these screens to the APIs.
