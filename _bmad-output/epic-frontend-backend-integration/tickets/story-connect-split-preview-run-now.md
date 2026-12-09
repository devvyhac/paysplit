---
id: 7
type: story
title: "Connect split preview and Run Now to the backend"
parent: epic-frontend-backend-integration
covers: [REQ-07]
context:
  - frontend/src/components/modals/RunSplitModal.tsx
  - frontend/src/api/mockClient.ts
  - frontend/src/pages/DashboardPage.tsx
  - frontend/src/pages/SplitRulesPage.tsx
after: [4, 5, 6]
backend_story: ../../initiative-paysplit/tickets/epic-split-execution-disbursements/tickets/story-pure-plan-split-engine-automatic-manual-run-now-execution-wa.md
implementation_plan: ../../initiative-paysplit/tickets/epic-split-execution-disbursements/tickets/story-pure-plan-split-engine-automatic-manual-run-now-execution-wa-plan.md
refined: false
hitl: false
risk: high
---

# Connect split preview and Run Now to the backend

Replace the local allocation preview and mock execution in `RunSplitModal` with the split API. The backend is authoritative for available funds, allocation order, rounding, skip reasons, eligibility and committed balances.

## Requirements

- Obtain an owned, confirmed, unexecuted `salary_payment_id`. The current frontend has no salary-payment list/detail API, so the backend salary history/read-model story must provide it before the modal can be fully wired.
- Call `POST /api/v1/splits/preview` with `{"salary_payment_id": "<uuid>"}` and bearer auth. Verified email is required. Render `base_amount_kobo`, `available_amount_kobo`, `remaining_kobo`, and each ordered item’s requested, allocated and available-before amounts, status and reason. Treat `blockers` as authoritative readiness state.
- On explicit confirmation, call `POST /api/v1/splits/run-now` with `Idempotency-Key` and `{"salary_payment_id": "<uuid>", "confirm": true}`. Generate one stable key per confirmation attempt and reuse it for network retries. Render the committed response; refresh salary and wallet balances from their backend read APIs.
- Handle `401`, `403 EMAIL_NOT_VERIFIED`, `403 ACCOUNT_INACTIVE`, `403 KYC_REQUIRED`, `403 TIER_LIMIT_EXCEEDED`, owner-scoped `404 SALARY_PAYMENT_NOT_FOUND`, `409 UNCONFIRMED_PAYMENT`, `409 ALREADY_EXECUTED`, `409 IDEMPOTENCY_CONFLICT`, `409 NO_ALLOCATIONS`, `409 BENEFICIARY_RESERVATION_UNAVAILABLE`, `409 FUNDING_MODE_MISMATCH`, and `422 VALIDATION_ERROR` using the shared error envelope.
- A 200 preview with `BENEFICIARY_RESERVATION_UNAVAILABLE` must explain that the current backend release cannot commit a positive beneficiary allocation. Never present a partial wallet-only execution for a mixed plan. Enable the mixed-plan flow after backend story 4.2 is delivered.

## Browser-to-API acceptance

Using a verified user with an owned confirmed payment and wallet-only active rules, open Run Now and verify the browser sends preview with that payment UUID. Confirm the displayed values and order match the API response. Verify Preview does not change execution records or balances. Confirm Run Now and verify the response trigger is `manual`; reload salary and wallet balances and match them to the ledger-backed API values. Retry with the same key and verify the same execution identity is returned. Try a foreign payment and an already-executed payment and verify the UI shows the API’s 404 and 409 errors. For a positive beneficiary allocation, verify the UI blocks confirmation and leaves all balances unchanged until backend story 4.2 is available.

## Backend dependency

- [Backend story 4.1](../../initiative-paysplit/tickets/epic-split-execution-disbursements/tickets/story-pure-plan-split-engine-automatic-manual-run-now-execution-wa.md)
- [Backend story 4.1 implementation plan](../../initiative-paysplit/tickets/epic-split-execution-disbursements/tickets/story-pure-plan-split-engine-automatic-manual-run-now-execution-wa-plan.md)
- Backend salary-payment history/read API is a prerequisite for supplying the payment ID from the UI; assign and link its backend ticket when that read model is refined.
- Positive beneficiary allocations require backend story 4.2.
