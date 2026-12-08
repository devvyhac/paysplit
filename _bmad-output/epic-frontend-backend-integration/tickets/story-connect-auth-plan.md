---
title: Resend email verification
type: feature
ticket: 1
created: '2026-12-08'
status: built
baseline_revision: '689f3807dcc34da7eaa237937ae96e0f0b7320e5'
route: oneshot
route_source: auto
review: quick
review_source: pinned
lenses_ran: [quick]
risk: high
context: [frontend/src/pages/AuthPage.tsx, frontend/src/api/client.ts, frontend/src/context/AppStateContext.tsx, frontend/src/App.tsx]
---

<frozen-after-approval reason="human-owned intent">

## Intent

**Traces:** REQ-01

**Problem:** Customers need an editable resend path after registration, unverified sign-in, or link failure.

**Approach:** Reuse the public resend endpoint and existing verification session handling. Show a generic confirmation, block concurrent submissions, and surface 429 responses.

</frozen-after-approval>

## Implementation Notes

The frontend client already exposes resend and verifies links. The change fits in the auth screen.

## Plan Change Log

## Review Triage Log

Independent review found Retry-After was hidden by CORS. FastAPI now exposes the header, and the Chromium resend scenario passed against separate frontend and API origins.

## Verification

- Run the frontend build.
- Verify the registration, unverified sign-in, invalid link, rate limit and resent-link dashboard flows in Chromium against FastAPI and disposable PostgreSQL.
- Record the browser results in Story 1 before starting Story 2.
