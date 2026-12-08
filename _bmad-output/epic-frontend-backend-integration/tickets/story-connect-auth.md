---
id: 1
type: story
title: "Connect registration and sessions to the backend"
parent: epic-frontend-backend-integration
covers: [REQ-01]
context: [frontend/src/pages/AuthPage.tsx, frontend/src/api/client.ts, frontend/src/context/AppStateContext.tsx, frontend/src/App.tsx]
after: []
refined: true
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

## Frontend handoff

- **Screen/Route:** `/auth` (AuthPage.tsx) — handles login, signup, email verification, forgot password, and reset password flows.
- **API Operations:**
  - `POST /api/v1/auth/register` — Register new user (RegisterRequest)
  - Opening `/verify-email?token=...` posts the single-use token to public `POST /api/v1/auth/verify-email`. HTTP 200 includes a session for a newly verified customer. The frontend loads `/auth/me` with the access token, replaces the link with `/dashboard`, and shows an email-confirmation notice. Invalid, expired, and used links return HTTP 400.
  - `POST /api/v1/auth/resend-verification` — Resend verification email (ResendVerificationRequest)
  - `POST /api/v1/auth/login` — Login with email/password, returns TokenPairResponse (access + rotating refresh token)
  - `POST /api/v1/auth/refresh` — Rotate refresh token, returns new TokenPairResponse
  - `POST /api/v1/auth/logout` — Revoke refresh token (LogoutRequest)
  - `POST /api/v1/auth/forgot-password` — Request password reset (ForgotPasswordRequest)
  - `POST /api/v1/auth/reset-password` — Reset password with token (ResetPasswordRequest)
  - `GET /api/v1/auth/me` — Get current user profile (UserSummaryResponse)
- **Auth Behavior:**
  - Access token stored in memory, attached via Authorization header
  - Refresh token stored in localStorage (withCredentials: true for cookie support)
  - Automatic token refresh on 401 responses via axios interceptor
  - Failed refresh redirects to `/auth?session=expired`
  - Email verification and password reset links handled via URL params (`?token=xxx&type=verify|reset`)
- **Error Handling:**
  - 429 rate limits shown with Retry-After
  - 401 on invalid/expired tokens
  - 400 validation errors for password strength, mismatched confirmations
- **Browser-to-API Acceptance Check:** From a fresh checkout, run frontend against FastAPI with configured API origin. Register a new user, verify email via link, sign in, wait for token refresh, sign out, request password reset, complete reset. Confirm no mock client is used for auth flows.
  - Verified in Chromium with FastAPI and disposable PostgreSQL. Open a new registration email link while signed out, confirm the dashboard notice, reload and confirm the session persists, then reopen the link in a fresh browser context and confirm the used-token error.
- **Blocking:** None — backend story 1.1 is complete and provides all required endpoints.

## Resend verification follow-up

Chromium passed against FastAPI and a fresh loopback-only disposable PostgreSQL cluster. Registration showed “Check your email” with the submitted address. Unverified sign-in returned `EMAIL_NOT_VERIFIED` and showed the same editable resend form. A superseded link offered resend with an empty editable email field. An unknown address received the same generic confirmation. The submit button was disabled during a delayed request, and the API's HTTP 429 displayed the retry time. Opening the newly resent link signed the customer in, opened the dashboard with “Your email has been verified,” and preserved the session across reload. The frontend production build passed. The browser test read links from the local email job payload.

A separate-origin Chromium run also passed. FastAPI exposed `Retry-After` to the browser and the 429 message included the wait time. Frontend source and the lockfile are in the Git index. The build output, dependencies and TypeScript build metadata are ignored.
