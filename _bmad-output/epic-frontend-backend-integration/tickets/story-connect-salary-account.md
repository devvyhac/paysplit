---
id: 3
type: story
title: "Connect salary collection account setup"
parent: epic-frontend-backend-integration
covers: [REQ-03]
context: [frontend/src/components/modals/AccountDetailsModal.tsx]
after: [2]
refined: false
hitl: false
risk: high
---

# Connect salary collection account setup

## Description

Eligible users can request their Paystack-backed salary collection account and retrieve its employer payment details.

## Requirements

- **REQ-03** WHEN an eligible user requests a salary account, the frontend shall submit provisioning through the salary account API.
- **REQ-03** WHEN a user returns to salary setup, the frontend shall retrieve the account through the salary account API.
- **REQ-03** WHEN the API returns an active account, the frontend shall display the returned bank details.
- **REQ-03** IF the API reports pending provisioning, THEN the frontend shall display the pending state.
- **REQ-03** IF the API rejects provisioning, THEN the frontend shall display the applicable failure state.

## Verification

Verify: Check an unapproved user, an approved user with pending provisioning, and an active account. Reload and confirm the same account details. Exercise an API failure and check that the UI does not display mock bank details. Keep sandbox pay-in simulation in backend test tooling.

## References

- Backend story 2.2 — _bmad-output/initiative-paysplit/tickets/epic-salary-collection-ledger/tickets/story-paystack-virtual-collection-account-pay-in-webhook-sandbox-s.md
- Existing frontend — frontend/src/components/modals/AccountDetailsModal.tsx

## Notes

- Risk: Incorrect employer payment details can misdirect salary.
- Verify that repeated submissions and reloads preserve a single backend account for the user.

## Frontend handoff

The navbar account menu, dashboard salary balance card, profile settings and unfunded split dialog open the shared Salary Account modal. Opening it issues `GET /api/v1/salary-account` through the shared bearer-authenticated client. The modal refreshes from the server on each open, cancels its request on close and discards its state when the user or route changes.

| Operation and response | Browser behavior |
| --- | --- |
| GET 200 with complete `active` account | Display `account_number`, `account_name` and `bank_name` for employer transfers. The account number can be copied. |
| GET 404 `COLLECTION_ACCOUNT_NOT_FOUND` | Offer setup. Other load errors offer a reload. |
| GET 200 with `pending` or POST 409 `PROVISIONING_IN_PROGRESS` | Display the pending state and offer a status refresh. |
| Bodyless POST 201 or 200 | Display the complete active details from FastAPI. HTTP 200 returns the existing account. Submission is disabled while the request is in flight. |
| POST 403 `KYC_REQUIRED` or `EMAIL_NOT_VERIFIED` | Explain the applicable verification requirement. The KYC action links to `/kyc`. |
| POST 502 or GET 200 with `failed` | Show a retryable setup failure. |

Provisioning requires a verified email and approved KYC. The shared client handles a 401 through session refresh. FastAPI scopes both operations to the bearer identity. The browser shows employer details only when the active response contains all three fields.

### Acceptance results

- Chromium signed in through the existing auth flow and opened the modal against real FastAPI and disposable loopback PostgreSQL with the local payment adapter fixture. Confirmed missing-account setup, the bodyless POST, disabled submission, and exact API-to-DOM agreement for all three bank fields. Clipboard readback matched the account number. Closing, reopening, reloading the page and opening via profile returned the same account ID and details.
- Two separate signed-in Chromium contexts submitted for the same customer. The second received HTTP 409, then GET reported `pending` with bank fields hidden. After completion, both contexts loaded identical account details. A repeated browser POST returned HTTP 200 with the original account, and the fixture observed one PostgreSQL row and one provider call.
- Verified the actual API's `KYC_REQUIRED` and `EMAIL_NOT_VERIFIED` responses, that the KYC link opened `/kyc`, and that another signed-in user could not retrieve the active account. Confirmed that POST 502 and a persisted `failed` status hid bank details and allowed a retry that reused the stored row. An unrelated 404 injected in Chromium exercised the generic load-error and recovery path.
- A second Chromium check entered through the navbar and held a real GET response while closing the modal. The old response could not populate the reopened modal. A test response missing the bank name kept all transfer details hidden, and reloading restored the complete API response.
- The frontend production build passed. The targeted salary collection integration and Paystack adapter suites passed all 15 tests with `DATABASE_URL` and `TEST_DATABASE_URL` explicitly set to the disposable loopback instance.

### Provider verification remaining

The follow-up traced the authenticated browser POST through `POST /api/v1/salary-account` and the collection-account service. The service checks eligibility, reserves a pending row, and calls the backend Paystack adapter outside the database transaction. The adapter sends `POST /customer` with the profile name, email and saved phone, then sends `POST /dedicated_account` with the returned customer code and preferred bank. Once active, the existing account returns HTTP 200 without another provider assignment.

**Live sandbox blocked by merchant DVA access.** With the test key configured and `test-bank` selected, the browser attempt reached Paystack. `POST /customer` returned HTTP 200 and `POST /dedicated_account` returned HTTP 403. PaySplit translated the provider rejection to HTTP 502. The PaySplit request ID was `389ff6bd-bcc6-4033-bdae-d7d6682a7c37`. Read-only checks with the same test integration returned HTTP 403 on both `GET /dedicated_account/available_providers` and `GET /dedicated_account`, with code `feature_unavailable` and message “Dedicated NUBAN is not available for your business”. Paystack must enable DVA access for this merchant before a live assignment can be verified.

1. In the Paystack Dashboard, check that Compliance and go-live are complete for the registered Nigerian merchant. Ask Paystack Support to confirm eligibility and enable Dedicated Virtual Accounts (Dedicated NUBAN) for the integration in Test Mode. Include the sanitized `feature_unavailable` response. Once enabled, use that merchant for the browser acceptance check. In test mode, obtain the test secret key under **Settings → API Keys & Webhooks**. Supply it to the backend process from a local secret store or an ignored root `.env` with restricted permissions. The root [environment example](../../../.env.example) lists the backend settings. Keep the sandbox bank at `test-bank`. If Paystack reports that the merchant cannot use DVAs, complete go-live if pending and confirm DVA access for that integration with Paystack support. If Paystack requires Nigerian customer validation for the merchant category, validate the consenting test customer's identity in Paystack before retrying. [DVA requirements](https://paystack.com/docs/payments/dedicated-virtual-accounts/)
2. Start FastAPI against disposable local PostgreSQL. Set `DATABASE_URL`, `TEST_DATABASE_URL` and `DIRECT_DATABASE_URL` explicitly to that instance. Register a fresh sandbox user, verify the email, save Nigeria and the consenting test user's Nigerian phone number in Profile & Settings, and complete sandbox KYC until approved. Confirm `GET /api/v1/salary-account` returns 404 before setup. For local database seeding, the fixture shape is in [the salary collection integration tests](../../../tests/integration/test_salary_collection.py).
3. Sign in through the browser and open Salary Account Setup. Confirm the first POST returns 201 and an active account. Reload and confirm GET returns the same account ID and bank details. Repeat the authenticated POST and confirm 200 with the same account, one stored row and no additional provider assignment. If provisioning fails, use a local backend debugger or instrumentation to identify customer creation versus DVA assignment. Record the provider HTTP status and a sanitized error message without recording the token, request body, phone number or account number.

The follow-up reran both Chromium fixture checks and the 15-test salary collection and Paystack adapter suite on disposable loopback PostgreSQL. Chromium confirmed HTTP 201, matching details after reload and HTTP 200 with one stored account and one adapter call on repeat.

[Story 4](story-verify-ledger-backed-balance.md) tracks the separate browser balance acceptance check after backend story 5.1 supplies the balance read API.

### Shared sign-out and refresh follow-up

The previous client reproduced the race in a controlled run. An authenticated 401 started refresh, logout cleared storage, and the delayed refresh then restored credentials and retried the request.

Sign Out now clears the browser session immediately. Outstanding requests from that session cannot update storage or retry under a new sign-in. FastAPI accepts the previous refresh token at `POST /api/v1/auth/logout` and follows its rotation chain under row locks to revoke the active successor. Repeating logout returns HTTP 200. Refreshing the revoked successor returns HTTP 401. A separate sign-in has its own refresh family. Previously issued access JWTs still expire on their configured schedule.

Chromium against FastAPI and disposable local PostgreSQL held a successful refresh response until logout returned. The delayed response was canceled, its successor was rejected by FastAPI, and a reload stayed signed out. Ordinary refresh, signing back in, and reading KYC status passed. Deterministic [client tests](../../../frontend/tests/session-refresh.test.mjs) covered queued 401s and a new sign-in while the old refresh and logout responses were pending. The backend auth and KYC suites passed 11 tests.
