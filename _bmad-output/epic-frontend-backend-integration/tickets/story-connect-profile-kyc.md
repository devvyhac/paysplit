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
