
- source_plan: `_bmad-output/epic-frontend-backend-integration/tickets/story-connect-salary-account-plan.md`
  summary: Prevent shared auth refresh from restoring credentials after logout.
  status: resolved
  evidence: Chromium verified that the delayed response cannot restore the session and FastAPI rejects the rotated successor. Deterministic tests cover queued requests and a newer sign-in. See [frontend Story 3](../epic-frontend-backend-integration/tickets/story-connect-salary-account.md#shared-sign-out-and-refresh-follow-up).
- source_plan: `_bmad-output/epic-frontend-backend-integration/tickets/story-connect-salary-account-plan.md`
  summary: Complete merchant-specific Paystack DVA sandbox verification.
  status: blocked
  evidence: The local Chromium fixture passed. With the test key configured, Paystack returned HTTP 403 and reported `feature_unavailable` on read-only DVA checks. The merchant needs Paystack DVA access before the live browser acceptance check can pass. See [frontend Story 3](../epic-frontend-backend-integration/tickets/story-connect-salary-account.md#provider-verification-remaining).
- source_plan: `_bmad-output/epic-frontend-backend-integration/tickets/story-verify-ledger-backed-balance.md`
  summary: Verify that the dashboard reflects a confirmed salary pay-in exactly once.
  status: blocked
  evidence: Backend Story 5.1 still needs to ship the authenticated ledger balance read. See [frontend Story 4](../epic-frontend-backend-integration/tickets/story-verify-ledger-backed-balance.md#blocked-by-backend-story-51).
