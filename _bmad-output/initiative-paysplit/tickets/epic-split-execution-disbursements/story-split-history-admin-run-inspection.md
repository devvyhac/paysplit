---
type: story
title: "Split history and admin run inspection"
status: review
epic: E04
prd: [FR-20, FR-32]
---

# Split history and admin run inspection

## Scope

- `GET /api/v1/splits?limit&offset`: the caller's split runs, newest first, with totals.
- `GET /api/v1/splits/{execution_id}`: one run with per-rule requested, allocated, status and reason. Another user's run returns 404.
- `GET /api/v1/admin/simulated-pay-ins?customer_id&status&limit&offset`: admin run list.
- `GET /api/v1/admin/simulated-pay-ins/{reference}`: now returns `salary_payment_id` and `split` (rule outcomes, remainder) once the run is processed.

## Verification status

Integration tests added in `test_split_execution.py` and `test_payment_simulator.py`. They need PostgreSQL and were **not run** in the authoring environment (none available). Run `pytest tests/integration` before closing. Unit and route-enumeration tests pass.

## Frontend handoff

- **Screens:** the customer Split History list and detail views (FR-20), and the admin pay-in run list and run detail (FR-32). No `frontend/` wiring ships in this story.
- **Contract:** bearer auth. Customer routes return 401 unauthenticated, 403 for an unverified email or an ineligible user, and 404 `SPLIT_EXECUTION_NOT_FOUND` for an unknown or foreign run. Admin routes return 403 for non-admins and 404 `SIMULATOR_DISABLED` when the simulator is off. Amounts are integer kobo. A run's `status` is one of `pending`, `successful`, `partially_completed` or `failed`. An item's `status` is one of `pending`, `success`, `failed`, `skipped` or `reversed`, with `reason` set when skipped.
- **Browser-to-API acceptance check:** sign in as a verified user, trigger Run Now on a credited salary payment, then open Split History in the browser. The list must show one row, and the detail must show each rule's allocated amount and the remainder, matching `POST /splits/run-now`.
- **Pending:** the salary-payment list that supplies `salary_payment_id` belongs to FR-22 (transactions, E05). Until that ships, the browser check needs the id from the pay-in response. Create the frontend wiring story and link it here.
