# PaySplit repository instructions

## Frontend handoff for backend stories

Before marking any new backend story done, document its connection to the existing `frontend/` app in the story file under **Frontend handoff**.

- Identify the affected screen, route, or user action and the API operation or event it depends on. Record the contract details the frontend needs, including relevant auth, status, and error behavior.
- Record one browser-to-API acceptance check. If a required API or frontend capability is pending, name the blocking story and the verification that remains.
- If the story has no direct UI, document the downstream frontend behavior it supports. If there is no frontend impact, state that with a brief reason.
- When UI wiring is tracked as a follow-up, create or update the corresponding BMad frontend story at backend completion and link the two tickets. If the wiring ships with the backend story, record the browser-to-API verification in that story.

Use the [frontend integration epic](_bmad-output/epic-frontend-backend-integration/epic-frontend-backend-integration.md) and its first four stories as examples.
