---
id: 1
type: story
title: "Connect registration and sessions to the backend"
parent: epic-frontend-backend-integration
covers: [REQ-01]
context: [frontend/src/pages/AuthPage.tsx]
after: []
refined: false
hitl: false
risk: high
---

# Connect registration and sessions to the backend

## Description

Users can register, verify their email, sign in, recover access, and sign out through the existing frontend.

## Requirements

- **REQ-01** WHEN a user submits registration, the frontend shall show the email verification step after the API accepts registration.
- **REQ-01** WHEN a user opens a verification or password reset link, the frontend shall submit its token through the corresponding auth endpoint.
- **REQ-01** WHEN a session can be refreshed, the frontend shall use the replacement credentials for subsequent requests.
- **REQ-01** IF the API rejects session refresh, THEN the frontend shall return the user to sign-in.
- **REQ-01** WHEN a user signs out, the frontend shall clear the authenticated session.

## Verification

Verify: From a fresh checkout, run the frontend against FastAPI with a configured API origin. Register, verify, sign in, refresh, sign out, and reset a password. Check an invalid token and a rejected refresh. Confirm frontend source and lockfile are tracked, generated dependencies and build files are ignored, and the live flow runs without the mock client.

## References

- Backend story 1.1 — _bmad-output/initiative-paysplit/tickets/epic-identity-onboarding-kyc/tickets/story-project-baseline-rotating-jwt-auth-email-verification-securi.md
- Existing frontend — frontend/src/pages/AuthPage.tsx

## Notes

- Risk: Account access depends on token rotation and correct session isolation.
- Verify that token values stay out of URLs after link handling and out of client logs.
