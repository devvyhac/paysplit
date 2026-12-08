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
