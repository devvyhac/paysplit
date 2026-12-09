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
backend_story_4_2: ../../initiative-paysplit/tickets/epic-split-execution-disbursements/tickets/story-idempotent-beneficiary-transfers-timeout-recovery-settlement-plan.md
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
- Handle `401`, `403 EMAIL_NOT_VERIFIED`, `403 ACCOUNT_INACTIVE`, `403 KYC_REQUIRED`, `403 TIER_LIMIT_EXCEEDED`, owner-scoped `404 SALARY_PAYMENT_NOT_FOUND`, `409 UNCONFIRMED_PAYMENT`, `409 ALREADY_EXECUTED`, `409 IDEMPOTENCY_CONFLICT`, `409 NO_ALLOCATIONS`, `409 FUNDING_MODE_MISMATCH`, and `422 VALIDATION_ERROR` using the shared error envelope.
- Render a positive beneficiary allocation as pending/processing from the committed response. Never label it paid until an authoritative execution read model reports success. Backend story 4.2 provides reserve and dispatch; the later transfer read-model capability remains required for refreshed terminal status.

## Browser-to-API acceptance

Using a verified user with an owned confirmed payment and active wallet and beneficiary rules, open Run Now and verify the browser sends preview with that payment UUID. Confirm values and order match the API and Preview changes no balances. Confirm Run Now and verify the response trigger is `manual`, beneficiary item status is `pending`, and salary balance reflects the reserve. Retry with the same key and verify the same execution identity is returned. Try a foreign payment and an already-executed payment and verify the UI shows the API’s 404 and 409 errors. Do not show a pending beneficiary item as paid; terminal status refresh waits on the transfer read-model API.

## Backend dependency

- [Backend story 4.1](../../initiative-paysplit/tickets/epic-split-execution-disbursements/tickets/story-pure-plan-split-engine-automatic-manual-run-now-execution-wa.md)
- [Backend story 4.1 implementation plan](../../initiative-paysplit/tickets/epic-split-execution-disbursements/tickets/story-pure-plan-split-engine-automatic-manual-run-now-execution-wa-plan.md)
- [Backend story 4.2](../../initiative-paysplit/tickets/epic-split-execution-disbursements/tickets/story-idempotent-beneficiary-transfers-timeout-recovery-settlement-plan.md)
- Backend salary-payment history/read API is a prerequisite for supplying the payment ID from the UI; assign and link its backend ticket when that read model is refined.
- Terminal transfer status refresh requires the backend transfer read model.
