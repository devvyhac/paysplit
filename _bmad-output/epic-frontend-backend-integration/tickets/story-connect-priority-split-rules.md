---
id: 6
type: story
title: "Connect priority split rules and expected salary day"
parent: epic-frontend-backend-integration
covers: [REQ-06]
context:
  - frontend/src/pages/SplitRulesPage.tsx
  - frontend/src/pages/DestinationsPage.tsx
  - frontend/src/pages/WalletDetailPage.tsx
  - frontend/src/pages/BeneficiaryDetailPage.tsx
  - frontend/src/pages/ProfileSettingsPage.tsx
after: [2, 5]
refined: false
hitl: false
risk: medium
---

# Connect priority split rules and expected salary day

Use the existing Split Rules, Destinations, destination detail, and Profile Settings screens.

## Requirements

- Load and edit owner-scoped rules using `GET /api/v1/rules`, `GET /api/v1/rules/{id}`, `POST /api/v1/rules`, and `PATCH /api/v1/rules/{id}`. The list is an array ordered by ascending priority, then creation date and ID. Rule inputs are `name`, `destination_type` (`wallet` or `beneficiary`), the matching `wallet_id` or `beneficiary_id`, `method` (`fixed` or `percentage`), integer `value` (positive kobo or 1–10000 basis points), and `priority` (1–10). For a PATCH that changes destination type, explicitly clear the old destination ID with `null`.
- Use `POST /api/v1/rules/{id}/activate`, `/pause`, or `/resume` from draft, active, or paused respectively, and `DELETE /api/v1/rules/{id}` to soft-delete. Use server-confirmed status and refresh destination metadata after mutations. Wallet and beneficiary reads return `existing_rule: {id, status}` for a live rule or `null` when no live rule is linked.
- Show the configured lifecycle status separately from current readiness. When an active rule’s owner is no longer KYC-approved or its destination has been archived or removed, show that it is blocked. Use the current KYC status and owner-scoped destination reads for this indicator.
- Use bearer auth for reads and verified email for writes. Handle `403 EMAIL_NOT_VERIFIED`, `403 KYC_REQUIRED` on activation or resume, owner-scoped `404 SPLIT_RULE_NOT_FOUND`, `404 WALLET_NOT_FOUND` or `404 BENEFICIARY_NOT_FOUND`, `409 INVALID_RULE_TRANSITION`, `409 RULE_ALREADY_EXISTS_FOR_DESTINATION` with `error.details.existing_rule_id`, and `422 VALIDATION_ERROR`.
- Save the salary day via `PUT /api/v1/me/expected-salary-day` with `{"expected_salary_day": 31}` (integer 1–31). Display the returned `next_expected_salary_date` as a calendar date. The server uses the Lagos calendar, clamps to month end, and treats today as upcoming. If the profile is missing (`422 PROFILE_REQUIRED`), route the user through profile setup.

## Browser-to-API acceptance

Sign in with verified email, create a wallet through Destinations, and create a fixed rule in Split Rules. Confirm `POST /api/v1/rules` returns `201` with `status: draft`. Reload the wallet detail and confirm its linked rule and status match the API. Attempt a second rule for the wallet and confirm the UI can open the existing rule from the `409` response. Confirm activation prompts for KYC on `403`. With KYC approved, activate, pause, resume, and delete the rule, then reload the wallet and confirm the link is cleared. For an active rule whose owner enters reverification or whose destination is archived, confirm the UI shows that the rule is blocked. Save day 31 in Profile Settings and confirm the displayed next date matches the value returned by the salary-day PUT.

## Backend dependency

- [Backend story 3.2 implementation plan](../../initiative-paysplit/tickets/epic-wallets-beneficiaries-rules/tickets/story-priority-split-rules-lifecycle-1-rule-per-destination-expect-plan.md)
- [Backend story 3.2](../../initiative-paysplit/tickets/epic-wallets-beneficiaries-rules/tickets/story-priority-split-rules-lifecycle-1-rule-per-destination-expect.md)
