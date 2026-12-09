# PaySplit repository instructions

## Frontend handoff for backend stories

Before marking any new backend story done, document its connection to the existing `frontend/` app in the story file under **Frontend handoff**.

- Identify the affected screen, route, or user action and the API operation or event it depends on. Record the contract details the frontend needs, including relevant auth, status, and error behavior.
- Record one browser-to-API acceptance check. If a required API or frontend capability is pending, name the blocking story and the verification that remains.
- If the story has no direct UI, document the downstream frontend behavior it supports. If there is no frontend impact, state that with a brief reason.
- When UI wiring is tracked as a follow-up, create or update the corresponding BMad frontend story at backend completion and link the two tickets. If the wiring ships with the backend story, record the browser-to-API verification in that story.

Use the [frontend integration epic](_bmad-output/epic-frontend-backend-integration/epic-frontend-backend-integration.md) and its first four stories as examples.

## Running tests: always use a local PostgreSQL

Integration tests wipe every table and are very slow against the remote Neon databases in `.env` (`DATABASE_URL`, `TEST_DATABASE_URL`). Never run tests against those.

- Use a **local** Postgres. If neither Docker nor Postgres is installed, install it first (for example Docker Engine, or `sudo apt install postgresql`) instead of falling back to the remote URLs.
- Preferred: `docker compose up -d postgres` (uses [docker-compose.yml](docker-compose.yml), `postgres:16-alpine` on `localhost:5432`). Without Docker, a native Postgres with the same credentials works.
- Create the test database once: `createdb`/`psql` a database named `paysplit_test` owned by user `paysplit` (password `paysplit`).
- Run tests with a command-line override, which takes precedence over `.env`, and without touching `.env`:

  ```bash
  TEST_DATABASE_URL=postgresql+psycopg://paysplit:paysplit@localhost:5432/paysplit_test uv run pytest tests -q
  ```

- The fixtures create the schema from the models (`Base.metadata.create_all`) when the database is empty, so no Alembic run is needed for tests. If a test database already has tables from an older run, drop and recreate it (`dropdb`/`createdb`) so new tables exist.
- Run only the tests relevant to your change (`-k` or a file path) while iterating; run the whole suite once at the end.

## Resuming work: read the roadmap first

At the start of a session about building or continuing PaySplit, read [the roadmap](_bmad-output/initiative-paysplit/roadmap.md): remaining steps, their status and the last session's notes. Before ending the session, update the step's tasks and status and add a Session log entry. A question that changes nothing needs no entry.
