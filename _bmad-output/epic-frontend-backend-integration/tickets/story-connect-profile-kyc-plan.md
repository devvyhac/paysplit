---
title: Connect profile and Didit identity verification
type: feature
ticket: 2
created: '2026-12-08'
status: built
baseline_revision: '689f3807dcc34da7eaa237937ae96e0f0b7320e5'
route: full
route_source: auto
review: quick
review_source: pinned
lenses_ran: [quick]
risk: high
context: [frontend/src/pages/ProfileSettingsPage.tsx, frontend/src/pages/KycOnboardingPage.tsx]
---

<frozen-after-approval reason="human-owned intent">

## Intent

**Traces:** REQ-02

Use the verified session and existing screens to save and reload profile data and resume identity verification from the backend next action.

## Boundaries & Constraints

**Always:** Use explicit disposable PostgreSQL settings for browser and integration checks. Keep raw identity values, codes and selfies out of persisted browser state.

**Never:** Infer KYC approval from a local submission or use the demo provider for signed-in customers.

</frozen-after-approval>

## Code Map

- `frontend/src/api/client.ts` provides authenticated requests and token refresh.
- `src/paysplit/modules/users/schemas.py` defines profile fields and server normalization.
- `src/paysplit/modules/kyc/schemas.py` and `src/paysplit/core/kyc_types.py` define evidence and resumption.

## Tasks & Acceptance

- [x] `frontend/src/api/customer.ts` maps profile and KYC routes and response types.
- [x] `frontend/src/pages/ProfileSettingsPage.tsx` loads and saves server fields and reports API failures.
- [x] `frontend/src/pages/KycOnboardingPage.tsx` resumes server actions and displays status, including pending and approved.
- [x] Run browser and targeted backend checks with explicit database URLs and record results in Story 2.

## Implementation Notes

Kept the local demo reachable through its explicit demo session. Live sessions use the server-confirmed profile and KYC state. The two profile mutations report partial success if contact details save and the later names request fails.

## Plan Change Log

## Review Triage Log

Independent review found stale approval after session restore and a selfie selection mismatch after status refresh. App hydration now reads KYC status, and liveness submits the selected file directly from the form. Both cases passed in Chromium.

## Verification

Chromium covered normalization, reload, profile validation, KYC start and resume, an incorrect challenge, liveness, pending reload and approval after a signed test webhook. The live Didit sandbox remains outstanding as recorded in the story.
