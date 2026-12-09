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

Eligible users can request their Flutterwave-backed salary collection account and retrieve its employer payment details.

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

Profile & Settings shows Account Details inline above Wallets. The navbar account menu, dashboard salary balance card and unfunded split dialog open the Salary Account modal. Both presentations use the same bearer-authenticated client and issue `GET /api/v1/salary-account` on mount. Closing the modal or leaving the page cancels any outstanding request.

| Operation and response | Browser behavior |
| --- | --- |
| GET 200 with complete `active` account | Display `account_number`, `account_name` and `bank_name` for employer transfers. The account number can be copied. |
| GET 404 `COLLECTION_ACCOUNT_NOT_FOUND` | Offer setup. Other load errors offer a reload. |
| GET 200 with `pending` or POST 409 `PROVISIONING_IN_PROGRESS` | Display the pending state and offer a status refresh. |
| Bodyless POST 201 or 200 | Display the complete active details from FastAPI. HTTP 200 returns the existing account. Submission is disabled while the request is in flight. |
| POST 403 `KYC_REQUIRED` or `EMAIL_NOT_VERIFIED` | Explain the applicable verification requirement. The KYC action links to `/kyc`. |
| POST 409 `PROVISIONING_OUTCOME_UNKNOWN` or GET 200 with pending review | Explain how to contact support and allow a status refresh. |
| POST 502 or GET 200 with `failed` | Show a retryable setup failure. |

Provisioning requires a verified email and approved KYC. The shared client handles a 401 through session refresh. FastAPI scopes both operations to the bearer identity. The browser shows employer details only when the active response contains all three fields.

### Acceptance results

- Chromium signed in through the existing auth flow and opened the modal against real FastAPI and disposable loopback PostgreSQL with the local payment adapter fixture. Confirmed missing-account setup, the bodyless POST, disabled submission, and exact API-to-DOM agreement for all three bank fields. Clipboard readback matched the account number. Closing, reopening, reloading the page and opening via profile returned the same account ID and details.
- Two separate signed-in Chromium contexts submitted for the same customer. The second received HTTP 409, then GET reported `pending` with bank fields hidden. After completion, both contexts loaded identical account details. A repeated browser POST returned HTTP 200 with the original account, and the fixture observed one PostgreSQL row and one provider call.
- Verified the actual API's `KYC_REQUIRED` and `EMAIL_NOT_VERIFIED` responses, that the KYC link opened `/kyc`, and that another signed-in user could not retrieve the active account. Confirmed that POST 502 and a persisted `failed` status hid bank details and allowed a retry that reused the stored row. An unrelated 404 injected in Chromium exercised the generic load-error and recovery path.
- A second Chromium check entered through the navbar and held a real GET response while closing the modal. The old response could not populate the reopened modal. A test response missing the bank name kept all transfer details hidden, and reloading restored the complete API response.
- The frontend production build passed. The targeted salary collection integration and Paystack adapter suites passed all 15 tests with `DATABASE_URL` and `TEST_DATABASE_URL` explicitly set to the disposable loopback instance.

- Chromium verified the restored inline Profile & Settings card against FastAPI and disposable loopback PostgreSQL with the payment fixture. Setup failure hid bank details, retry displayed the three API fields, copying matched the API account number, and reload preserved the account. The card fit the mobile viewport and the dashboard modal still loaded the account.

### Flutterwave sandbox verification

1. Obtain a Nigerian Flutterwave v3 test secret key and set `FLUTTERWAVE_SECRET_KEY` in the ignored backend `.env`. Leave `FLUTTERWAVE_VIRTUAL_ACCOUNT_BANK_CODE` blank to use the provider default. See the [environment example](../../../.env.example).
2. Set `DATABASE_URL`, `TEST_DATABASE_URL` and `DIRECT_DATABASE_URL` explicitly to disposable local PostgreSQL. Apply Alembic migrations before starting FastAPI. The provider migration preserves historical rows and halts if an existing account has active or pending provisioning with the previous provider or has stored bank details. Reconcile those accounts and incoming payments before cutover.
3. Register a fresh sandbox user, verify email, save country Nigeria and a phone number, and complete KYC using Flutterwave-compatible sandbox identity data. Salary Account Setup discloses that clicking setup sends the approved BVN or NIN and contact details to Flutterwave. The backend sends that data to `POST /v3/virtual-account-numbers` for a permanent NGN account.
4. Confirm the first browser POST returns 201 and active bank details. Reload and confirm GET returns the same account ID and details. Repeat POST and confirm HTTP 200 with the same account, one stored row and one upstream assignment. If Flutterwave may have accepted the request but its response could not be confirmed, PaySplit keeps the row pending to avoid assigning a second account. Reconcile the original `tx_ref` before retrying.
5. For provider pay-ins, configure a publicly reachable HTTPS webhook ending in `/api/v1/webhooks/payments` and set the same random hash in Flutterwave and `FLUTTERWAVE_WEBHOOK_SECRET`. FastAPI checks `verif-hash`, verifies the transaction with Flutterwave, matches the original `tx_ref`, and credits the verified amount in kobo once per transaction ID.

Local Chromium against FastAPI and disposable PostgreSQL passed setup, repeat POST, reload and error handling with a payment fixture. Adapter contract tests used the Flutterwave response shape, and FastAPI integration tests verified two distinct payments to the same virtual account and replayed one transaction without a second credit. The merchant Test Mode browser check passed on 2026-12-09 using a fresh local sandbox fixture seeded with Flutterwave's documented test BVN. Flutterwave returned HTTP 200 with an active permanent account and a placeholder note instead of an account name. PaySplit initially returned HTTP 409 and held the account pending. The adapter now uses the name supplied in the request when an active Test Mode account omits its name. The rerun returned HTTP 201, displayed the three bank fields, returned the same account on GET after reload, and returned HTTP 200 on repeat POST with one stored row and one upstream assignment for that user. Funding the account and receiving a real provider webhook were outside this check. [Static NGN virtual accounts](https://developer.flutterwave.com/docs/virtual-accounts/ngn) · [Flutterwave webhook contract](https://developer.flutterwave.com/docs/webhooks)

In a later Test Mode check, two different Flutterwave order references retrieved via the provider API returned the same account number. The database rejected the second local assignment. PaySplit now returns HTTP 409 with `PROVISIONING_OUTCOME_UNKNOWN`, records the provider order reference for reconciliation, and leaves the original account active. A PostgreSQL regression check verifies the second user cannot see the assigned account number or trigger a new assignment by retrying.

### Previous provider verification

The previous Paystack test integration accepted customer creation and returned HTTP 403 on the DVA request. Paystack's read-only DVA checks returned `feature_unavailable`. This prompted the provider switch.

[Story 4](story-verify-ledger-backed-balance.md) tracks the separate browser balance acceptance check after backend story 5.1 supplies the balance read API.

### Shared sign-out and refresh follow-up

The previous client reproduced the race in a controlled run. An authenticated 401 started refresh, logout cleared storage, and the delayed refresh then restored credentials and retried the request.

Sign Out now clears the browser session immediately. Outstanding requests from that session cannot update storage or retry under a new sign-in. FastAPI accepts the previous refresh token at `POST /api/v1/auth/logout` and follows its rotation chain under row locks to revoke the active successor. Repeating logout returns HTTP 200. Refreshing the revoked successor returns HTTP 401. A separate sign-in has its own refresh family. Previously issued access JWTs still expire on their configured schedule.

Chromium against FastAPI and disposable local PostgreSQL held a successful refresh response until logout returned. The delayed response was canceled, its successor was rejected by FastAPI, and a reload stayed signed out. Ordinary refresh, signing back in, and reading KYC status passed. Deterministic [client tests](../../../frontend/tests/session-refresh.test.mjs) covered queued 401s and a new sign-in while the old refresh and logout responses were pending. The backend auth and KYC suites passed 11 tests.
