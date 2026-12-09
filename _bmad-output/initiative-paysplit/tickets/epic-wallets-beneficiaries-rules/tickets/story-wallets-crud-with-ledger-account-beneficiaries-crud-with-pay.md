---
id: 1
type: story
title: "Wallets CRUD with ledger account & Beneficiaries CRUD with Flutterwave resolution"
parent: epic-wallets-beneficiaries-rules
covers: [E03-REQ-01, E03-REQ-02, E03-REQ-03]
okrs: [OKR-3, OKR-4, OKR-5]
invariants: [INV-1, INV-14]
after: ['2.1', '2.2']
refined: true
hitl: false
risk: medium
---

# Wallets CRUD with ledger account & Beneficiaries CRUD with Flutterwave resolution

## Description

Users create, edit, and archive purpose-based Wallets backed by zero-balance ledger accounts, and resolve/save external Beneficiaries via Flutterwave with encrypted, masked account numbers.

## Requirements

- **E03-REQ-01 — Create wallet:** WHEN an authenticated user creates a valid wallet, the wallet API shall return the new wallet with a zero NGN balance.
- **E03-REQ-01 — Read wallets:** WHEN a user lists wallets, the wallet API shall return only that user's active wallets with ledger-derived balances.
- **E03-REQ-01 — Update wallet:** WHEN the owner submits valid wallet changes, the wallet API shall persist the changes.
- **E03-REQ-01 — Validate target:** IF an optional wallet target is zero or negative, THEN the wallet API shall reject the request.
- **E03-REQ-01 — Prevent funded removal:** IF a wallet has a nonzero balance, THEN the wallet API shall reject removal.
- **E03-REQ-01 — Prevent pending removal:** IF a wallet has a pending transaction, THEN the wallet API shall reject removal.
- **E03-REQ-01 — Preserve wallet history:** WHEN the owner removes an eligible wallet, the wallet API shall archive the wallet.
- **E03-REQ-02 — List banks:** WHEN an authenticated user requests the bank list, the bank API shall return the provider's supported banks.
- **E03-REQ-02 (OKR-3) — Resolve account:** WHEN the sandbox verifies submitted bank details, the beneficiary API shall return the resolved account name.
- **E03-REQ-02 — Invalid account:** IF the provider rejects bank details as invalid, THEN the beneficiary API shall return a correction error.
- **E03-REQ-02 — Provider unavailable:** IF the provider is temporarily unavailable, THEN the beneficiary API shall return a retryable error.
- **E03-REQ-03 — Save beneficiary:** WHEN a user submits valid beneficiary details with a confirmed account name, the beneficiary API shall save the beneficiary.
- **E03-REQ-03 — Update beneficiary:** WHEN the owner submits valid beneficiary changes, the beneficiary API shall persist the changes.
- **E03-REQ-03 — Revalidate changed details:** IF the bank or account number changes, THEN the beneficiary API shall verify the new details before saving.
- **E03-REQ-03 — Read beneficiaries:** WHEN a user lists beneficiaries, the beneficiary API shall return only that user's active beneficiaries.
- **E03-REQ-03 — Preserve beneficiary history:** WHEN the owner removes a beneficiary, the beneficiary API shall archive the beneficiary.
- **E03-REQ-03 — Protect storage:** WHEN the beneficiary API stores an account number, it shall encrypt the number.
- **E03-REQ-03 (OKR-4) — Mask responses:** WHEN the beneficiary API returns a saved account number, it shall mask the number.
- **E03-REQ-01 / E03-REQ-03 — Enforce ownership:** IF a user requests another user's destination by ID, THEN the destination API shall refuse access.
- **E03-REQ-01 / E03-REQ-02 / E03-REQ-03 (OKR-5) — Document contract:** WHEN OpenAPI is generated, the API shall describe destination request, response, and error schemas.

## Invariants & Boundaries

- INV-1 — Integer money in kobo with NGN currency.
- INV-14 — Protect sensitive identifiers in storage, responses, and logs.
- Saving destinations leaves transfers, fund movement, and split execution to their owning stories.

## Verification

| Case | Input or condition | Expected result | Check |
| --- | --- | --- | --- |
| Wallet lifecycle | Create, retrieve, update, and remove an empty wallet | One linked ledger account at zero. Updated metadata persists. Removal hides the wallet from active listings while preserving its record. | API and database |
| Removal guard | Funded wallet or recorded pending transaction | Removal is rejected. Wallet remains active. | API and database |
| Ownership | Anonymous caller or a second user checking another user's destination | Authentication failure or owner-scoped denial. No destination data returned or changed. | API |
| Bank lookup | Supported bank, valid sandbox details, invalid details, provider outage | Bank list and resolved name for valid input. Distinct correction and retry behavior on failures. | Sandbox and API |
| Beneficiary lifecycle | Save, retrieve, edit, change bank details, remove | Server revalidates changed details. Failed validation preserves prior data. Active list excludes removed record. | API and database |
| Account confidentiality | Save or edit with a known account number | Encrypted storage, masked saved responses, no raw number in logs. Saving schedules no transfer. | API, database, and logs |
| Client contract | Generate OpenAPI | Wallet, bank, and beneficiary routes expose success and failure schemas the frontend can consume. | OpenAPI |

## References

- parent — _bmad-output/initiative-paysplit/tickets/epic-wallets-beneficiaries-rules/epic-wallets-beneficiaries-rules.md
- architecture — _bmad-output/initiative-paysplit/arch-spine-paysplit/arch-spine-paysplit.md#ad-6--centralized-backend-kyc-gate-and-encrypted-pii
- spec — docs/PaySplit Backend Master Build Specification for AI Agents.md#e4-wallets-beneficiaries-and-split-rules

## Architecture handoff

- Keep wallets and beneficiaries in separate FastAPI modules. Use the existing authenticated-user dependency, owner-scoped queries, and shared error envelope.
- Create the wallet and its zero-balance ledger account in one database transaction using the existing ledger service. Read the balance in integer kobo. Serialize removal eligibility with ledger posting so a wallet with funds or pending activity stays available.
- Extend the existing PaymentProvider port and Flutterwave adapter for bank listing and account resolution. Verify changed bank details on the server before saving. Encrypt stored account numbers and return masked values. Keep provider credentials and raw account numbers out of logs.
- Preserve destination IDs and history on removal. Rule lifecycle and movement of funds belong to later stories. The current ledger records posted entries. Use an explicit persisted pending operation for the removal guard. The implementation plan must identify its source before wiring the guard and document how later wallet operations register pending work.

## Frontend handoff

- Destinations, Create Wallet, and Wallet Detail use authenticated list, create, detail, update, and removal operations under /api/v1/wallets. Show the server-confirmed balance and preserve the wallet in view when removal conflicts with funds or pending activity.
- Add Beneficiary and Beneficiary Detail use GET /api/v1/banks and POST /api/v1/beneficiaries/resolve before saving through /api/v1/beneficiaries. Show the resolved account name for confirmation. Update and removal use the beneficiary detail endpoint. Keep saved account numbers masked and require fresh input when bank details change.
- Reuse the authenticated frontend session from the integration epic's story 1. Surface invalid bank details as a correction and temporary provider errors as retryable. Use the final OpenAPI response and error fields when wiring the screens.
- Browser-to-API acceptance check. Sign in, create a wallet, reload, and confirm its balance is zero. Attempt to remove a funded or pending wallet and confirm it remains listed. Resolve a sandbox bank account, save it, reload to confirm the number stays masked, then remove the beneficiary and confirm it leaves the active list.
- If the frontend wiring is deferred at backend completion, create and link the BMad follow-up using this handoff and record the browser checks still pending.
- **Follow-up frontend story:** `_bmad-output/epic-frontend-backend-integration/tickets/story-connect-wallets-beneficiaries.md` (Story 5 in `epic-frontend-backend-integration`, `REQ-05`). Browser-to-API checks remain pending until that story is implemented.
