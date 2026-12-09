---
id: 8
type: story
title: "Connect beneficiary disbursements and wallet-to-salary"
parent: epic-frontend-backend-integration
covers: [REQ-07]
context:
  - frontend/src/components/modals/RunSplitModal.tsx
  - frontend/src/pages/WalletDetailPage.tsx
  - frontend/src/api/mockClient.ts
after: [7]
backend_story: ../../initiative-paysplit/tickets/epic-split-execution-disbursements/tickets/story-idempotent-beneficiary-transfers-timeout-recovery-settlement-plan.md
refined: false
hitl: false
risk: high
---

# Connect beneficiary disbursements and wallet-to-salary

Wire the existing split and wallet screens to the backend's transfer reservation and internal wallet movement contracts.

## Requirements

- On Run Now, send `POST /api/v1/splits/run-now` with bearer auth, `confirm: true`, and one reusable `Idempotency-Key`. A successful beneficiary item is initially `pending`; present that state as processing and never as paid. The backend reserves salary to pending payout before queuing dispatch.
- Handle split outcomes through the shared API error envelope, including `403 EMAIL_NOT_VERIFIED`, `403 KYC_REQUIRED`, `403 TIER_LIMIT_EXCEEDED`, `409 ALREADY_EXECUTED`, `409 IDEMPOTENCY_CONFLICT`, and `409 FUNDING_MODE_MISMATCH`.
- On Wallet Detail, offer an amount entry for `POST /api/v1/wallets/{id}/move-to-salary` with bearer auth, verified email, integer `amount_kobo`, and `Idempotency-Key`. Reuse the same key after network uncertainty. Show success only from the returned `ledger_transaction_id`; refresh wallet and salary balances from their read APIs.
- Surface `400 INSUFFICIENT_FUNDS`, `403 EMAIL_NOT_VERIFIED`, `403 KYC_REQUIRED`, `403 TIER_LIMIT_EXCEEDED`, `404 WALLET_NOT_FOUND`, and `409 IDEMPOTENCY_CONFLICT` without optimistic balance changes.
- Transfer terminal state refresh is blocked on a backend transfer read model. Until then, retain the committed pending state and do not infer success or failure from elapsed time.

## Browser-to-API acceptance

Using an eligible verified account, confirm a split with one beneficiary allocation and verify the browser receives the committed `pending` item after the reserve. Replay the same request key and verify the response remains the same execution. In Wallet Detail, move an available amount from a funded wallet to salary, verify the request body and idempotency header, then reload both balances and confirm they reflect the backend ledger. Replay the same key and verify no second movement. Try an amount above the wallet balance and an unverified user and verify the error is shown with no optimistic balance update.

## Backend dependency

- [Backend story 4.2](../../initiative-paysplit/tickets/epic-split-execution-disbursements/tickets/story-idempotent-beneficiary-transfers-timeout-recovery-settlement-plan.md)
- [Split preview and Run Now integration](story-connect-split-preview-run-now.md)
- A transfer read endpoint is still needed to refresh pending beneficiary items to terminal outcomes.
