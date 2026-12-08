# CLAUDE.md

Internal DevOps ticket portal. **Read PLAN.md first**: it holds the decisions and the phase
plan. Keep the phase status in README.md current.

## Running things

- **uv is not on PATH**: use `py -3.11 -m uv ...` (it manages Python 3.12 for the project), or call
  `api/.venv/Scripts/python.exe -m pytest` directly.
- **API tests need Postgres**: `docker compose up -d db` (port 5433). Each run recreates a
  `devops_portal_test` database and applies the Alembic migrations.
- **Vitest must run from an uppercase `D:\` working directory.** From `d:\...` (the Bash
  tool's default) Vitest loads itself twice and fails with "failed to find the current suite". Use
  the PowerShell tool with `Set-Location <repo>\web` first.
- Compose ports: web 3030, api 8030, db 5433, all on 127.0.0.1. The kind cluster
  (`local-dev/`, `task up`) serves on 3040. Other local projects use
  REDACTED. Don't touch their containers.
- kind, helm and task must be on PATH.
  `task` is a native Windows exe: run it from the PowerShell tool in `local-dev/`.
- Python scripts that edit files must use `encoding="utf-8"`: the default here is cp1252.
- **`docker compose build` / `up --build` fails from Git Bash** ("failed to execute bake").
  Run it from the PowerShell tool. Plain `docker build` works anywhere.
- Compose runs **web**, **api** (with the background jobs loop in-process), **agent**
  (`python -m app.agent`, image target `agent`; the only container with the agent connectors'
  secrets), db, **mailpit** (:8025), **fake-jira** (:8031) and
  **fake-llm** (:8032, `api/scripts/fake_llm.py`; the `llm` connector in
  `deploy/connectors/compose.yaml` points at it). Email
  lands in Mailpit; `GET http://localhost:8025/api/v1/search?query=...` to check it in tests.
- **fake-k8s** (:8033, `api/scripts/fake_k8s.py`) is the compose stack's cluster for the diagnosis
  agent (namespace `shop`, crash-looping `checkout-api`). On kind the agent reads the real cluster
  (`task demo` runs the same broken app there).

## Conventions

- API: async SQLAlchemy 2, one Alembic migration per schema change (hand-written, named
  `NNNN_slug.py`). Ruff for lint and format (line length 100). Settings only via `app/config.py`.
- Auth: the token is the source of truth for roles. Guard endpoints with `CurrentUserDep`,
  `ContributorDep` or `AdminDep` from `app/auth/deps.py`, and mirror the guard in the UI with
  `<RequireRole>`.
- Integrations are **connectors** (`app/connectors/`): a type with a pydantic config schema,
  secret fields and a `test()`. Sources: Git YAML (Helm ConfigMap) > admin UI (DB, Fernet-encrypted
  secrets) > deprecated env. Never return secret values from the API.
- The assistant is reached through `request.app.state.runtime.get_assistant(session)` (rebuilt when
  connectors change). Tests wire it to `scripts/fake_llm.py` in-process (`tests/conftest.py`).
- LLM calls go through `app/llm/client.py` (`make_llm_client`) only. It uses the official
  `anthropic` SDK for every provider (LiteLLM proxy, Anthropic, Bedrock).
- Web: Tailwind v4, brand color tokens in `src/styles.css`, shared pieces in
  `src/components/ui.tsx`; merge classes with `cn()` (`src/lib/cn.ts`) so callers can override.
- Tickets: workflow rules live in `api/app/services/tickets.py` (TEAM/REQUESTER_TRANSITIONS).
  The API returns `permissions` with each ticket and the UI only renders what it allows.
- Forms: definitions + validation in `api/app/forms.py`; the UI mirrors `show_if` in
  `web/src/lib/tickets.ts`. Keep the two in step.
- Timestamps that order the timeline are set in Python (`utcnow`), not by Postgres `now()`.
- API tests run each test in a rolled-back transaction (`tests/conftest.py`), so seeded
  migration data stays put. Use the `actors` fixture for signed-in personas.
- Notifications: call `services.notify.notify()` inside the same transaction as the change
  (it writes the bell row + email outbox + pg_notify). Never send email from a request handler.
- Background jobs live in `app/worker.py` and run as a loop inside the api
  (`PORTAL_BACKGROUND_JOBS=inprocess`; off in tests) or in `python -m app.worker`. Each takes an
  advisory lock or `SKIP LOCKED`, so several processes are safe. Pass `now` into jobs (tests
  time-travel that way).
- Diagnosis agent (`app/agent/`): tools live in `tools.py`, one per connector capability, and
  every result goes through `redact.clean()`. It runs in its own container
  (`python -m app.agent`, `service.py`: `AgentPool`, approved changes, connection tests); the
  api and the agent share only Postgres. A connector type the agent uses needs
  `runs_in="agent"` and an entry in the chart's `portal.agentConnectorTypes` (only the agent pod
  gets its Secrets). Tools that change things are built with `actions.write_tool()` (a
  `WriteSpec`: prepare / execute / undo): calling one only records an `AgentAction` proposal; the
  api marks it approved and the agent makes it (`actions.claim` / `perform`), or at once if the
  connector's rule says `auto`. They're offered only when the connector has `allow_writes`. PRs
  come only from `portal-agent/` branches; nothing merges (`fake_ops` returns 403 on merge and
  tests assert no MERGE call). Tests call `runner.run_agent` directly with the fake LLM and
  `fake_k8s` / `fake_ops` over ASGI transports, and set `app.state.agent_inline` to do the
  agent's part of an approval inside the request.
- `Ticket.updated_at` means human activity: it's set by `record()`. Use `touch=False` for
  bookkeeping events.
