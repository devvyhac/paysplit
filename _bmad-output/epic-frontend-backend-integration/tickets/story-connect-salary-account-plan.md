---
title: Connect salary collection account setup
type: feature
ticket: 3
created: '2026-12-09'
status: built
baseline_revision: '87b7e3bc770d59f1b6f0c0fd14e153e7effbb2e9'
route: full
route_source: auto
risk: high
review: quick
review_source: pinned
lenses_ran: [quick]
review_loop_iteration: 0
context:
  - frontend/src/components/modals/AccountDetailsModal.tsx
  - _bmad-output/epic-frontend-backend-integration/arch-epic-frontend-backend-integration/arch-epic-frontend-backend-integration.md
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Traces:** REQ-03

**Problem:** The existing account modal shows local data and simulates a credit. Eligible customers need the bank details issued to them for actual employer transfers.

**Approach:** Connect the existing entry points to a shared modal that reads and provisions the account through authenticated FastAPI operations. Make the server response authoritative for employer payment details.

## Boundaries & Constraints

**Always:** Preserve the existing sign-in, token refresh and KYC flows. Use explicit disposable loopback PostgreSQL URLs for both database variables. Keep account details scoped to the current authenticated user.

**Never:** Story 4 owns ledger-backed balance verification. Sandbox pay-in simulation belongs in backend test tooling.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
| --- | --- | --- | --- | --- |
| REQ-03 | First entry | GET returns 404 COLLECTION_ACCOUNT_NOT_FOUND | Offer account setup with no bank details | Distinguish other load failures and offer reload |
| REQ-03 | Provision | Approved verified customer submits | Send bodyless POST and display complete active details from HTTP 201 | Disable submission while in flight |
| REQ-03 | Return | Reopen modal or reload then reopen | GET returns the same saved details | Display the latest server state |
| REQ-03 | Repeat | Account already active | POST returns 200 with original account | No duplicate account or provider call |
| REQ-03 | Pending | GET returns pending or POST returns 409 PROVISIONING_IN_PROGRESS | Show pending and offer status refresh | Keep transfer details hidden |
| REQ-03 | Ineligible | POST returns 403 KYC_REQUIRED or EMAIL_NOT_VERIFIED | Explain the required verification and link to existing KYC where appropriate | Keep transfer details hidden |
| REQ-03 | Provider failure | POST returns 502 or GET returns failed | Show a retryable failure | Keep transfer details hidden |

</frozen-after-approval>

## Code Map

- `frontend/src/api/client.ts` supplies authenticated GET and POST with shared token refresh.
- `frontend/src/api/customer.ts` shows the existing API module and error envelope conventions.
- `frontend/src/App.tsx` opens the shared account modal from navbar and feature pages.
- `src/paysplit/modules/collection_accounts/router.py`, `schemas.py` and `service.py` define bearer auth, fields, statuses, provider errors and idempotency.
- `src/paysplit/modules/kyc/service.py` and `src/paysplit/modules/auth/dependencies.py` define provisioning eligibility.

## Tasks & Acceptance

**Execution:**

- [x] Add typed salary-account requests under `frontend/src/api/` using the existing client.
- [x] Replace simulation in `frontend/src/components/modals/AccountDetailsModal.tsx` with server-backed states, employer details and copy behavior. In `frontend/src/App.tsx`, scope modal content to the open view and current user so a stale response cannot populate a later session.
- [x] Update the modal entry points in `frontend/src/components/layout/TopNavbar.tsx`, `frontend/src/components/dashboard/KpiRow.tsx`, and `frontend/src/pages/ProfileSettingsPage.tsx` to use setup language and retire placeholder payment details. Update direct references to the removed simulation where they point customers to the account screen.
- [x] Exercise the matrix with Chromium against real FastAPI and PostgreSQL, substituting a local payment adapter fixture. Run the frontend build and targeted salary collection backend tests.
- [x] Record the API contract and results in `_bmad-output/epic-frontend-backend-integration/tickets/story-connect-salary-account.md`. Check available Paystack sandbox eligibility and document any exact outstanding live check. Commit only Story 3 work using configured identity.

**Acceptance Criteria:**

- REQ-03 WHEN an authenticated customer opens salary setup after signing in or reloading, the browser shall retrieve the current account from FastAPI.
- REQ-03 WHEN an account is active and complete, the browser shall display the API's account number, account name and bank name.
- REQ-03 WHEN setup is rejected or pending, the browser shall display its state without employer transfer details.

## Implementation Notes

The shared modal owns transient API state and replaces the local simulation.

## Plan Change Log

## Review Triage Log

Quick review found one high and one medium concern. Low, false and maybe-false counts were zero.

| Verdict | Route | Evidence |
| --- | --- | --- |
| High | Defer | The shared client can persist a late refresh response after logout. Existing profile and KYC requests used the same interceptor at the baseline. |
| Medium | Defer | Live Paystack DVA assignment needs a merchant test key. Story 3 records the exact check under the requested local verification fallback. |

## Design Notes

Keep complete payment details in the shared modal so profile and dashboard render a single account entry point. Use server errors and state to show eligibility and recovery actions. Use separate browser contexts for simultaneous submissions and verify the single stored row.

## Verification

- Run `npm run build` from `frontend/`.
- Run `uv run pytest tests/integration/test_salary_collection.py tests/unit/test_paystack_adapter.py` with both database URLs explicitly set to the disposable local test database.
- Verify browser sign-in, KYC eligibility, pending, provider error and retry, duplicate submission and reload. Compare the returned account ID and bank details with the DOM and confirm a single account row.

The production build, 15 targeted tests and both Chromium checks passed. See [Story 3](story-connect-salary-account.md#acceptance-results).
