
- source_plan: `_bmad-output/epic-frontend-backend-integration/tickets/story-connect-salary-account-plan.md`
  summary: Prevent shared auth refresh from restoring credentials after logout.
  status: resolved
  evidence: Chromium verified that the delayed response cannot restore the session and FastAPI rejects the rotated successor. Deterministic tests cover queued requests and a newer sign-in. See [frontend Story 3](../epic-frontend-backend-integration/tickets/story-connect-salary-account.md#shared-sign-out-and-refresh-follow-up).
- source_plan: `_bmad-output/epic-frontend-backend-integration/tickets/story-connect-salary-account-plan.md`
  summary: Verify live Flutterwave static virtual account provisioning.
  status: resolved
  evidence: Real Flutterwave Test Mode creation passed in Chromium with HTTP 201, the same account after reload, and HTTP 200 on repeat with one provider assignment for the test user. See [frontend Story 3](../epic-frontend-backend-integration/tickets/story-connect-salary-account.md#flutterwave-sandbox-verification).
- source_plan: `_bmad-output/epic-frontend-backend-integration/tickets/story-verify-ledger-backed-balance.md`
  summary: Verify that the dashboard reflects a confirmed salary pay-in exactly once.
  status: blocked
  evidence: Backend Story 5.1 still needs to ship the authenticated ledger balance read. See [frontend Story 4](../epic-frontend-backend-integration/tickets/story-verify-ledger-backed-balance.md#blocked-by-backend-story-51).
