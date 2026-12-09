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

### Paystack sandbox verification

Paystack replaces Flutterwave as the payment provider (2026-12-09), after a Paystack test key returned an active dedicated account for `POST /customer` followed by `POST /dedicated_account` with `preferred_bank: "test-bank"` (Test Bank, NGN, `PAY-WITH-TRANSFER-RECURRING`). The earlier `feature_unavailable` blocker no longer applies to that merchant.

**Browser contract is unchanged.** `GET` and bodyless `POST /api/v1/salary-account` return the same `SalaryAccountResponse` and the same 200, 201, 403, 404, 409 and 502 behavior listed above. The only UI change is the consent sentence in `SalaryAccountDetails.tsx`, which now discloses that name, email and phone number go to Paystack. PaySplit no longer sends BVN or NIN to the provider.

1. Set `PAYMENT_PROVIDER=paystack`, `PAYSTACK_SECRET_KEY` (test key) and optionally `PAYSTACK_DVA_PREFERRED_BANK=test-bank` in the ignored backend `.env`. See the [environment example](../../../.env.example). Apply Alembic through `0011_paystack` against a disposable PostgreSQL database. The migration halts if an account from another real provider is active or pending.
2. Register a fresh sandbox user, verify email, save a phone number and complete KYC. Click Set Up Salary Account.
3. Confirm the first browser POST returns 201 with active Test Bank details. Reload and confirm GET returns the same account ID. Repeat POST and confirm HTTP 200, one stored row and one upstream assignment. PaySplit reads any existing active Paystack account for the customer before assigning, so a retry after an unconfirmed assignment cannot create a second account. A timeout or 5xx on the assignment keeps the row pending with `PROVISIONING_OUTCOME_UNKNOWN`.
4. Paystack's `test-bank` returned the same account number (`1238598672`) for the customer used in the check. PaySplit enforces a unique account number, so a second user receives HTTP 409 `PROVISIONING_OUTCOME_UNKNOWN`. Use one sandbox user per sandbox database, or a live-mode bank, for multi-user checks.
5. For provider pay-ins, expose `/api/v1/webhooks/payments` over HTTPS and set it as the test webhook URL in the Paystack dashboard. FastAPI verifies `x-paystack-signature` (HMAC-SHA512 of the raw body with the secret key), verifies the transaction with `GET /transaction/verify/{reference}`, matches the receiving account number, and credits the verified kobo amount once per reference. Provider-verified credits require `PAYOUT_FUNDING_MODE=verified_funds` on a dedicated database. Simulator databases reject them with `FUNDING_MODE_MISMATCH`.

**Remaining verification:** The adapter contract tests and the full unit suite pass. The Chromium run against FastAPI and PostgreSQL with the real Paystack test key is pending, and the integration suite must be run against disposable local PostgreSQL.

### Previous provider verification

The previous Paystack test integration accepted customer creation and returned HTTP 403 on the DVA request. Paystack's read-only DVA checks returned `feature_unavailable`. This prompted the provider switch.

[Story 4](story-verify-ledger-backed-balance.md) tracks the separate browser balance acceptance check after backend story 5.1 supplies the balance read API.

### Shared sign-out and refresh follow-up

The previous client reproduced the race in a controlled run. An authenticated 401 started refresh, logout cleared storage, and the delayed refresh then restored credentials and retried the request.

Sign Out now clears the browser session immediately. Outstanding requests from that session cannot update storage or retry under a new sign-in. FastAPI accepts the previous refresh token at `POST /api/v1/auth/logout` and follows its rotation chain under row locks to revoke the active successor. Repeating logout returns HTTP 200. Refreshing the revoked successor returns HTTP 401. A separate sign-in has its own refresh family. Previously issued access JWTs still expire on their configured schedule.

Chromium against FastAPI and disposable local PostgreSQL held a successful refresh response until logout returned. The delayed response was canceled, its successor was rejected by FastAPI, and a reload stayed signed out. Ordinary refresh, signing back in, and reading KYC status passed. Deterministic [client tests](../../../frontend/tests/session-refresh.test.mjs) covered queued 401s and a new sign-in while the old refresh and logout responses were pending. The backend auth and KYC suites passed 11 tests.
