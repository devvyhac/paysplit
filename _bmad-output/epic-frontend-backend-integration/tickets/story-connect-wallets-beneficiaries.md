---
id: 5
type: story
title: "Connect wallets and beneficiaries CRUD with Flutterwave bank resolution"
parent: epic-frontend-backend-integration
covers: [REQ-05]
context:
  - frontend/src/pages/DestinationsPage.tsx
  - frontend/src/pages/WalletDetailPage.tsx
  - frontend/src/pages/BeneficiaryDetailPage.tsx
  - frontend/src/components/modals/CreateWalletModal.tsx
  - frontend/src/components/modals/AddBeneficiaryModal.tsx
after: [1]
refined: false
hitl: false
risk: medium
---

# Connect wallets and beneficiaries CRUD with Flutterwave bank resolution

## Description

Signed-in users can create, edit, and archive purpose-based Wallets backed by zero-balance ledger accounts, and list banks, resolve account names via Flutterwave, and create, edit, and soft-remove masked Beneficiaries through the existing frontend.

## Requirements

- **REQ-05 — Wallets list & create:** WHEN an authenticated user opens Destinations or submits Create Wallet, the frontend shall use `GET /api/v1/wallets` (`limit`, `cursor`) and `POST /api/v1/wallets` and display server-confirmed integer kobo balances (`balance_kobo`, `currency="NGN"`).
- **REQ-05 — Wallet detail & archive guards:** WHEN a user edits or removes a wallet on Wallet Detail, the frontend shall use `GET /api/v1/wallets/{id}`, `PATCH /api/v1/wallets/{id}`, and `DELETE /api/v1/wallets/{id}`, preserving the wallet in view on `409 WALLET_HAS_FUNDS` or `409 WALLET_HAS_PENDING_ACTIVITY`.
- **REQ-05 — Bank list & account resolution:** WHEN a user opens Add Beneficiary or changes bank details, the frontend shall load `GET /api/v1/banks`, call `POST /api/v1/beneficiaries/resolve`, display the resolved `account_name` for confirmation, surface `400 INVALID_BANK_ACCOUNT` as a correction error, and surface `502 PAYMENT_PROVIDER_ERROR` (`retryable: true`) as retryable.
- **REQ-05 — Beneficiaries CRUD & masking:** WHEN a user saves, updates, lists, or removes a beneficiary, the frontend shall use `/api/v1/beneficiaries` endpoints, display only `account_number_masked` (`******1234`), and require fresh account number input when bank details change.
- **REQ-05 — Auth & ownership:** IF the user's email is unverified (`403 EMAIL_NOT_VERIFIED`) or a resource returns `404 WALLET_NOT_FOUND` / `404 BENEFICIARY_NOT_FOUND`, THEN the frontend shall surface the backend error state without falling back to mock data.

## Verification

Sign in, create a wallet, reload, and confirm its balance is zero. Attempt to remove a funded or pending wallet and confirm it remains listed with the conflict message. Resolve a sandbox bank account, save the beneficiary, reload to confirm the account number stays masked, then remove the beneficiary and confirm it leaves the active list.

## References

- Backend story 3.1 — _bmad-output/initiative-paysplit/tickets/epic-wallets-beneficiaries-rules/tickets/story-wallets-crud-with-ledger-account-beneficiaries-crud-with-pay.md
- Existing frontend — frontend/src/pages/DestinationsPage.tsx, frontend/src/pages/WalletDetailPage.tsx, frontend/src/pages/BeneficiaryDetailPage.tsx, frontend/src/components/modals/CreateWalletModal.tsx, frontend/src/components/modals/AddBeneficiaryModal.tsx

## Notes

- Reuse the authenticated session from story 1 (`story-connect-auth.md`).
- `existing_rule` on `WalletResponse` and `BeneficiaryResponse` returns `null` until backend story `3.2` (`split_rules`) ships.
