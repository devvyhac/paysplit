---
id: 2
type: story
title: "Connect profile and Didit identity verification"
parent: epic-frontend-backend-integration
covers: [REQ-02]
context: [frontend/src/pages/KycOnboardingPage.tsx]
after: [1]
refined: false
hitl: false
risk: high
---

# Connect profile and Didit identity verification

## Description

Signed-in users can save their profile and resume identity verification using the backend’s next action.

## Requirements

- **REQ-02** WHEN a user saves profile details, the frontend shall display the profile returned by the API.
- **REQ-02** WHEN onboarding opens, the frontend shall resume the next action reported by the KYC status endpoint.
- **REQ-02** WHEN the backend requests identity evidence, the frontend shall submit it through the corresponding KYC endpoint.
- **REQ-02** IF verification is pending or rejected, THEN the frontend shall display the status reported by the backend.
- **REQ-02** WHEN the backend reports approval, the frontend shall display the approved onboarding state.

## Verification

Verify: Exercise profile save, BVN/NIN submission, a challenge when requested, and liveness through the sandbox. Reload during pending review and check that the UI reflects the status after a backend webhook update. Verify rejected and invalid inputs.

## References

- Backend story 1.2 — _bmad-output/initiative-paysplit/tickets/epic-identity-onboarding-kyc/tickets/story-profile-setup-dojah-bvn-nin-liveness-kyc-webhook-eligibility.md
- Existing frontend — frontend/src/pages/KycOnboardingPage.tsx

## Notes

- Risk: Identity data and incorrect approval affect privacy and eligibility.
- Check that raw BVN, NIN, codes, and selfie payloads are absent from persisted client state and logs.

## Implementation and verification

The signed-in Profile screen reads `GET /api/v1/me`, patches names with `PATCH /api/v1/me`, and saves country, phone, and the nullable salary day with `PUT /api/v1/me/profile`. The email address is read-only. The KYC screen reads `GET /api/v1/kyc/status` on entry and reload, then uses the returned next action to start or restart identity verification, submit a challenge or selfie, display pending status, or show approval.

- **Chromium passed:** profile save and reload preserved the edited name, normalized E.164 phone and salary day 31. The UI showed the invalid-phone API error and accepted a corrected save.
- **Chromium passed:** a missing profile blocked KYC start with the API error and a link to Profile. BVN submission showed masked identity data and the challenge. Reload restored the challenge, an incorrect code showed an API error, and the correct code advanced to liveness. Selfie submission moved the UI to pending and reload restored pending. After a signed test webhook, status refresh showed approval and the dashboard link. Browser storage checks found no raw BVN, rejected code or selfie payload.
- **Automated checks passed:** production frontend build and nine targeted backend auth/profile/KYC integration tests. FastAPI and pytest received explicit URLs to the same disposable loopback PostgreSQL cluster for their sequential runs. The tests did not connect to Neon.
- **Didit sandbox outstanding:** the browser used the repository's deterministic verification adapter under FastAPI. Live Didit BVN/NIN responses, any sandbox challenge, liveness decision and provider-delivered webhook remain unverified.

The follow-up browser pass refreshed status after selecting the selfie, submitted that selection, completed approval through the test webhook, and restored the approved state on dashboard reload.

### Live Didit follow-up

Didit sandbox request `req_e61783b14ba9` reached `POST /v3/database-validation/` and returned HTTP 400. PaySplit sent `nga_national_id` as a JSON field and omitted the service selector. The response listed `bvn` and `selfie` under `fields_required_by`, consistent with Didit applying the default BVN service to the NIN request.

The adapter now posts multipart with an explicit Nigeria service. NIN sends the saved customer names and the national ID field. BVN sends the BVN and the decoded JPEG or PNG selfie as a file part. A full identity match still requires a separate passive-liveness result. For BVN, PaySplit reuses the submitted selfie in memory for that check. NIN prompts for a selfie after the identity match. Both provider calls explicitly set `save_api_request=false`. In that mode, Didit documents `request_id` as a transient correlation ID. A persisted call would instead return a decision-capable session ID for that individual check. PaySplit leaves the provider session reference empty for the new standalone flow and derives approval only from the two successful provider checks. [Didit database validation](https://docs.didit.me/standalone-apis/database-validation) · [Didit passive liveness](https://docs.didit.me/standalone-apis/passive-liveness)

- **Local verification passed.** Chromium exercised Story 1 signup and email verification, profile save, both lookup methods, a provider HTTP 400 and retry for each method, partial-match status and method restored on reload, NIN liveness after reload, BVN liveness retry after a simulated HTTP 503 and reload, and approval after reload. The browser used real FastAPI endpoints, the Didit adapter with HTTP fixtures, and disposable PostgreSQL. Raw fixture IDs and selfie data were absent from client storage and API logs.
- **Automated verification passed.** 28 adapter, profile/KYC integration, and KYC privacy tests passed, along with the frontend production build, Ruff, and mypy for the changed backend modules. `TEST_DATABASE_URL` and `DATABASE_URL` both explicitly targeted the fresh loopback PostgreSQL cluster.
- **Live verification outstanding.** The configured sandbox key authenticated to the Didit sandbox scenario catalog (HTTP 200). A provider-approved standalone Nigeria NIN and name pair, BVN and matching selfie, and passive-liveness image were unavailable. With those fixtures, run both multipart lookups and a passive-liveness check, then confirm the actual stateless comparison fields, liveness decision, and local approval/reload. The stateless flow has no provider session decision to poll or associate with a webhook.

## Frontend handoff

`/kyc` loads `GET /api/v1/kyc/status` on entry and reload. All KYC routes require a verified signed-in account. `POST /api/v1/kyc/start` accepts `id_type` and an 11-digit `identifier`. Didit BVN also requires `selfie_image` as a JPEG or PNG data URL and returns `422 KYC_INVALID_SELFIE` for missing or invalid image input. A lookup HTTP 400 is shown as `KYC_VERIFICATION_FAILED` and can be retried. A no-match is a rejected status, while a partial or inconclusive standalone lookup remains unapproved and offers a fresh attempt. Successful NIN returns `submit_liveness`. BVN can return `complete` or, if the separate liveness request fails, `submit_liveness` to retry via `POST /api/v1/kyc/liveness` without repeating the lookup. The status response contains only masked identity data.

Browser-to-API acceptance check passed with provider fixtures in the local HTTP mock. Submit BVN plus selfie, simulate passive-liveness failure, reload, and confirm that the UI asks only for a selfie. Submit it and reload again to confirm server-owned approval. The live counterpart is pending the provider-approved fixtures listed above.
