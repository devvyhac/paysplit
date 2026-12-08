---
title: PaySplit frontend and backend integration technical design
template: arch-epic
version: 1.1.0
status: final
created: "2026-12-08"
updated: "2026-12-08"
sources:
  - ../epic-frontend-backend-integration.md
  - ../tickets/story-connect-auth.md
  - ../tickets/story-connect-profile-kyc.md
  - ../tickets/story-connect-salary-account.md
  - ../tickets/story-verify-ledger-backed-balance.md
  - ../tickets/story-connect-wallets-beneficiaries.md
---

# PaySplit frontend and backend integration technical design

## Table of Contents

- [Context and inherited spine](#context-and-inherited-spine)
- [Codebase grounding](#codebase-grounding)
- [Story seam contracts](#story-seam-contracts)
- [Component and state flows](#component-and-state-flows)
- [Invariants and decisions](#invariants-and-decisions)
- [Stack](#stack)
- [Spine impact and deferred](#spine-impact-and-deferred)

## Context and inherited spine

The [standalone frontend integration epic](../epic-frontend-backend-integration.md) uses the existing React app and FastAPI deployment. FastAPI owns the session, customer data, verification status, salary account and ledger. The browser renders API responses and uses the configured API origin. Verify each flow by observing browser requests, responses and visible UI state. The epic sets no numeric performance or cost thresholds.

## Codebase grounding

- The [frontend screens](../../../frontend/src/pages), [API client](../../../frontend/src/api/client.ts) and [session context](../../../frontend/src/context/AppStateContext.tsx) provide the browser entry points.
- The [auth router](../../../src/paysplit/modules/auth/router.py), [user schemas](../../../src/paysplit/modules/users/schemas.py) and [KYC schemas](../../../src/paysplit/modules/kyc/schemas.py) define the API payloads.
- The [Didit adapter](../../../src/paysplit/adapters/verification/didit.py) calls Didit from the backend. The [KYC state rules](../../../src/paysplit/core/kyc_types.py) derive the next action.
- The [test bootstrap](../../../tests/conftest.py) can fall back to the configured database. Supply an explicit disposable PostgreSQL URL before starting either FastAPI or the test runner.

## Story seam contracts

All paths below are relative to `/api/v1`.

| Requirement | Browser and API contract | Acceptance evidence |
| --- | --- | --- |
| Account access (REQ-01) | Registration and resend accept with HTTP 202. Resend sends `{email}` to `POST /auth/resend-verification`. Show identical confirmation for accepted addresses, suppress duplicate submissions in flight, and show a retry message on HTTP 429. Offer editable resend after registration, an `EMAIL_NOT_VERIFIED` login error, and an invalid or expired verification link. | Register, attempt unverified sign-in, resend, and open the resent link in Chromium. Verify the session, dashboard notice, and rejected link behavior. |
| Profile and identity (REQ-02) | Read `GET /me` for names and nullable profile. Save names with `PATCH /me` and profile with `PUT /me/profile`. Use the returned names, normalized country and phone, and nullable salary day. Load `GET /kyc/status` on entry and reload. Render the backend status and next action. | Save and reload the profile. Start and resume KYC. Exercise API errors. Record which live Didit sandbox steps were available. |
| Collection account (REQ-03) | Use authenticated `POST /salary-account` to provision and `GET /salary-account` to retrieve. Render pending, active, and error states from FastAPI. Display employer bank details from the active account response. | Verify eligibility and failure, then reload an active account and confirm the same bank details. |
| Balance (REQ-04) | Use the ledger-backed read operation once backend story 5.1 supplies its schema. Format integer kobo as NGN and show unavailable when the read fails. | Apply a sandbox pay-in, reload, replay the same provider event, and compare the UI against the exact API balance. |
| Wallets and beneficiaries (REQ-05) | Use `/wallets`, `/banks`, `/beneficiaries/resolve` and `/beneficiaries`. Render integer kobo and masked account numbers. Show archive conflicts, invalid account input, and retryable provider errors. | Create and reload a wallet, exercise archive guards, then resolve, save, reload and remove a sandbox beneficiary. |

[Salary account router](../../../src/paysplit/modules/collection_accounts/router.py), [wallet router](../../../src/paysplit/modules/wallets/router.py), [beneficiary and bank routers](../../../src/paysplit/modules/beneficiaries/router.py).

## Component and state flows

For email verification, the browser submits the link token to `POST /auth/verify-email`. A newly verified customer receives a session. The browser hydrates the user through `GET /auth/me`, replaces the verification URL with `/dashboard`, and displays “Your email has been verified.” Rejected links offer resend. The authenticated client rotates credentials on refresh and returns the customer to sign-in if refresh fails.

| KYC next action | Browser response |
| --- | --- |
| `start_kyc` or `restart_kyc` | Show BVN or NIN input. Submit `id_type` and the 11-digit `identifier` to `POST /kyc/start` after the customer confirms. |
| `submit_code` | Submit the customer's `code` to `POST /kyc/submit-code` when the server requests it. |
| `submit_liveness` | Submit `selfie_image` to `POST /kyc/liveness`. |
| `await_verification` | Display pending status. Read `GET /kyc/status` on reload to reflect the server's latest decision. |
| `complete` | Display the approved state from the status response. |

After each successful KYC action, render the returned status and next action. On request failure, show the API error and let the user retry. The backend selects Didit for Nigeria and processes provider decisions.

## Invariants and decisions

### AD-1 — Authenticated API client

- **Binds** REQ-01 through REQ-05.
- **Prevents** Divergent session, refresh, and sign-out behavior across screens.
- **Rule** Route authenticated requests through the existing session-aware client. Use the same session hydration for sign-in and newly verified customers.

### AD-2 — Server-owned verification state

- **Binds** REQ-02 profile and identity, REQ-03 collection account.
- **Prevents** A reload restarting verification or an optimistic approval unlocking a salary account.
- **Rule** Derive the active KYC step from `next_action` and display approval from the API status. Keep raw identifiers, challenge codes, and selfies out of storage and logs.

### AD-3 — Database isolation for verification

- **Binds** Browser and backend verification for both requested stories.
- **Prevents** Test requests or migrations reaching Neon through the test bootstrap or application defaults.
- **Rule** Provision a disposable PostgreSQL instance. Pass its URL explicitly as `TEST_DATABASE_URL` to tests and `DATABASE_URL` to FastAPI. Confirm both resolve to the disposable instance before launching tests.

### AD-4 — Backend-owned balances and payment details

- **Binds** REQ-03 through REQ-05.
- **Prevents** Fixture balances, stale bank details, or local state presenting a successful financial operation.
- **Rule** Display account details and integer kobo from successful API responses. Keep the user-visible failure state when an API operation fails.

## Stack

| Dependency | Checked lockfile version |
| --- | --- |
| React | 18.3.1 |
| Axios | 1.22.0 |
| Vite | 6.4.6 |
| FastAPI | 0.165.2 |

## Spine impact and deferred

The epic consumes existing APIs. It adds no schema migration or public contract. The backend owns provider credentials, webhook handling, and ledger writes.

The balance story owner must confirm the deployed read schema when backend story 5.1 ships. Update Story 2's verification wording during its build to match the current Didit adapter and record any sandbox scenarios that cannot be exercised. Record Story 1 browser acceptance in its ticket before beginning Story 2.
