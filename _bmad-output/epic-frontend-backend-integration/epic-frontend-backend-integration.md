---
type: epic
title: "PaySplit frontend and backend integration"
refined: false
risk: high
---

# PaySplit frontend and backend integration

## Outcome

A user can sign in, complete verification, and retrieve a real salary collection account from the existing frontend. The dashboard shows the ledger-backed balance once the backend read API is available.

## Requirements

- **REQ-01 — Account access.** Connect registration, verification, authentication, and password recovery to the backend. Source: backend story 1.1.
- **REQ-02 — Profile and identity.** Connect profile and resumable KYC to backend state. Source: backend story 1.2.
- **REQ-03 — Collection account.** Connect provisioning and bank details to the salary account API. Source: backend story 2.2.
- **REQ-04 — Balance.** Verify exact ledger-backed salary balances in the frontend after a sandbox pay-in. Sources: backend story 2.1 and planned backend story 5.1.
- **REQ-05 — Wallets and beneficiaries.** Connect wallet CRUD (with ledger-derived balances and archive guards), Flutterwave bank listing/account resolution, and masked beneficiary CRUD to the backend. Source: backend story 3.1.
- **REQ-06 — Split rules and salary day.** Connect destination rules, KYC-gated lifecycle actions, and the computed expected salary date. Source: backend story 3.2.
- **REQ-07 — Split execution and internal wallet return.** Connect preview/Run Now beneficiary transfer reservations and the wallet-to-salary action with backend idempotency and eligibility errors. Sources: backend stories 4.1 and 4.2.

## Done when

- The first three browser flows work against FastAPI with configured sandbox services.
- A confirmed pay-in updates the displayed balance once, including when the provider event is replayed.

## Boundaries

- Use the existing frontend screens as the starting point.
- Wallets, beneficiaries, split execution, statements, and admin UI follow their own backend capabilities.
- The ledger and payment webhooks remain backend-owned.

## Notes

- The backend initiative explicitly excludes UI. This standalone epic tracks the integration work and references the completed backend stories.
- Start with authentication, then profile and KYC, then salary account setup. The balance story also waits for the backend balance read API.
- For future capabilities, agree on the API contract at story kickoff and verify each browser-to-API journey as part of delivery.
