---
id: 2
type: story
title: "Priority Split Rules lifecycle, 1-rule-per-destination & expected salary date"
parent: epic-wallets-beneficiaries-rules
covers: [E03-REQ-04, E03-REQ-05, E03-REQ-06]
okrs: [OKR-3, OKR-4, OKR-5]
invariants: [INV-1, INV-8, INV-9]
after: [1, '1.2']
refined: true
hitl: false
risk: medium
---

# Priority Split Rules lifecycle, 1-rule-per-destination & expected salary date

## Description

Users create, activate (KYC-gated), pause, resume, edit, and soft-delete priority split rules (max 1 non-deleted per destination) and configure an informational expected salary day (1-31).

## Requirements

- **E03-REQ-04.** WHEN an owner creates or edits a rule, PaySplit shall validate its priority, method, amount, and destination and reject duplicate live rules.
- **E03-REQ-05.** WHEN an owner changes rule configuration or lifecycle, PaySplit shall audit the mutation and require approved KYC for activation and resume.
- **E03-REQ-06.** WHEN a customer saves a salary day from 1 through 31, PaySplit shall return the next Lagos calendar date with month-end fallback.

## Verification

- A duplicate live rule returns `409 RULE_ALREADY_EXISTS_FOR_DESTINATION` and the existing rule ID. PostgreSQL also enforces uniqueness under concurrent creation.
- Activation without approved KYC returns `403 KYC_REQUIRED`. Approved customers can activate, pause, resume, or delete the rule, and successful writes create audit records.
- The salary-day API stores 31 and returns the last day of a shorter month when applicable. Saving the date schedules no financial action.

## References

- parent — _bmad-output/initiative-paysplit/tickets/epic-wallets-beneficiaries-rules/epic-wallets-beneficiaries-rules.md
- spec — docs/PaySplit Backend Master Build Specification for AI Agents.md#e4-wallets-beneficiaries-and-split-rules
- spec — docs/PaySplit Backend Master Build Specification for AI Agents.md#e5-salary-account-and-pay-in
- [Implementation plan](story-priority-split-rules-lifecycle-1-rule-per-destination-expect-plan.md)

## Frontend handoff

- **Split Rules (`/split-rules`).** Use bearer-authenticated `GET /api/v1/rules` and `GET /api/v1/rules/{id}` for owner-scoped reads. The list is an array ordered by priority (1 first), creation time, and ID. Verified-email users can create drafts with `POST /api/v1/rules` (`201`), change configuration with `PATCH /api/v1/rules/{id}` (`200`), and soft-delete with `DELETE /api/v1/rules/{id}` (`200`, status `deleted`). Creation requires `name`, `destination_type`, the matching `wallet_id` or `beneficiary_id`, `method`, integer `value` (positive kobo for `fixed` or 1–10000 basis points for `percentage`), and integer `priority` (1–10). PATCH accepts partial fields. When changing destination type, send `null` for the old ID.
- **Lifecycle.** Send verified-email `POST /api/v1/rules/{id}/activate`, `/pause`, or `/resume`. Successful responses return `200` with the updated rule. Handle `403 EMAIL_NOT_VERIFIED`, `403 KYC_REQUIRED` for activate/resume, owner-scoped `404 SPLIT_RULE_NOT_FOUND`, `404 WALLET_NOT_FOUND` or `404 BENEFICIARY_NOT_FOUND` for a missing/foreign/inactive destination, `422 VALIDATION_ERROR`, `409 INVALID_RULE_TRANSITION`, and `409 RULE_ALREADY_EXISTS_FOR_DESTINATION` with `error.details.existing_rule_id`.
- **Readiness.** A configured `active` status persists through KYC or destination changes. Frontend story 6 tracks the blocked indicator using current KYC and destination reads.
- **Destinations and detail (`/destinations`, `/destinations/wallet/:id`, `/destinations/beneficiary/:id`).** Wallet and beneficiary GETs return `existing_rule: {id, status}` for a draft, active, or paused rule and `null` after deletion.
- **Profile Settings (`/profile`).** Replace the salary-day save with verified-email `PUT /api/v1/me/expected-salary-day` and integer `expected_salary_day` (1–31). A `200` returns the stored day and `next_expected_salary_date` as `YYYY-MM-DD` using Lagos calendar days. Handle `422 VALIDATION_ERROR` or `422 PROFILE_REQUIRED` if the user's profile is missing. The date is informational.
- **Browser-to-API check.** Sign in with a verified account, create a wallet, save a rule, and reload wallet detail to confirm the API's draft rule ID and status appear. Attempt a duplicate, confirm the UI handles `409` and follows the existing ID, then test the KYC gate and the activate/pause/resume/delete cycle. Save day 31 in Profile Settings and confirm the displayed date matches the PUT response. Browser verification is pending [frontend integration story 6](../../../../epic-frontend-backend-integration/tickets/story-connect-priority-split-rules.md), which wires these screens to the APIs.
