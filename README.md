# DevOps Portal

An internal portal where teams sign in with Microsoft Entra ID and open tickets with the DevOps
team: problems, bugs, feature requests and new services. The plan, decisions and phases are in
[PLAN.md](PLAN.md).

**Status:** Phase 4 (the AI assistant) done; Phase 5 under way. Built so far:
- **Phase 0:** Entra sign-in and roles, the app shell, the Helm chart, CI.
- **Phase 1:** ticket types with an admin form builder, the request form, the workflow,
  assignment, comments and internal notes, attachments, watchers, the timeline, the queue,
  search, and admin pages for services, categories, users and teams.
- **Phase 2:** the notification bell (live), email through a worker (SMTP/SES), per-person email
  settings, SLA timers with warnings and breach alerts, auto-close, and Jira Data Center links.
- **Phase 3:** the metrics dashboard for the DevOps team (volume, reasons, MTTA/MTTR, SLA
  compliance, aging, time in status, workload), with filters and CSV export.
- **Phase 4:** the AI assistant: known fixes shown while a request is typed ("This solved it" =
  a deflection), a streaming chat widget that can turn a conversation into a ticket, reviewed
  knowledge-base summaries of resolved tickets (pgvector), AI tiles on the dashboard, and
  **connectors**: integrations configured in Git (Helm values) or in Admin → Connectors.

- **Phase 5 (in progress):** the diagnosis agent. Slice 1: the agent loop in the worker, the
  read-only Kubernetes connector, service "where it runs" mappings, the Diagnosis card on tickets
  (live steps, internal-note result, rating, share with the requester), auto-run per ticket type
  and an admin kill switch. Then read-only connectors for Argo CD, Jenkins, Prometheus, Loki,
  Elasticsearch, CloudWatch and AWS, Nexus IQ CVE triage (developer / DevOps / security), and
  write actions: PRs in Bitbucket Data Center and Azure DevOps Server 2019 and Jenkins runs, each
  proposed by the agent and run only after a Contributor approves it (or `approval_mode: auto`
  per connector/repo/job), with undo. The agent runs in its own container (image, Deployment,
  ServiceAccount); the api runs the background jobs. Fake versions of every system (`api/scripts/fake_ops.py`)
  run in compose and kind; no real credentials are configured yet.

## Run it locally

Two ways:

- **docker compose** (below): the quickest loop for coding.
- **kind**: the real Helm chart on a local Kubernetes cluster. See [local-dev/](local-dev/README.md):
  `cd local-dev && task up`, then http://localhost:3040.

Compose needs Docker.

```bash
cp .env.example .env          # optional: the defaults run in dev sign-in mode
docker compose up -d --build
```

| What | Where |
|---|---|
| Portal | http://localhost:3030 |
| API docs | http://localhost:8030/api/docs |
| Postgres | `localhost:5433` (user/password `portal`) |
| Mailpit (every email sent) | http://localhost:8025 |
| Fake Jira Data Center | http://localhost:8031 |
| Fake LLM gateway (stands in for LiteLLM) | http://localhost:8032 |
| Attachments | the `attachments` Docker volume |

The portal is three containers: **web**, **api** (which also runs the background jobs: email,
SLA alerts, Jira sync, knowledge base) and **agent** (the diagnosis agent: runs, approved
changes, connection tests for its connectors; the only one holding those connectors' secrets).
They share only Postgres. Email setup for real
deployments (SES) and Jira Data Center are covered in [docs/integrations.md](docs/integrations.md).

**The assistant locally** talks to a fake LLM gateway (`api/scripts/fake_llm.py`), configured as
the `llm` connector in `deploy/connectors/compose.yaml`. To use your LiteLLM proxy instead, put
`PORTAL_LLM_BASE_URL`, `PORTAL_LLM_API_KEY`, `PORTAL_LLM_MODEL` and `PORTAL_LLM_EMBEDDING_MODEL` in
`.env` and run `docker compose up -d`. To fill the knowledge base from already-resolved tickets
(e.g. the demo data): `docker compose exec api python -m scripts.kb_backfill --approve`.

**Demo data for the dashboard:** `docker compose exec api python -m scripts.seed_demo` adds
about 330 realistic tickets over the last 90 days (run it again to replace them; `--remove`
deletes them; other tickets are never touched). Then sign in as Cole Contributor or Ada Admin
and open http://localhost:3030/dashboard.

In dev mode the sign-in page lets you pick a persona: **Ada Admin**, **Cole Contributor**
(DevOps team), **Uma User** (Payments) or **Dan Data** (Data). To use real Entra sign-in, follow
[docs/entra-setup.md](docs/entra-setup.md).

## Develop

**API** (`api/`, Python 3.12 + uv):

```bash
cd api
uv sync
docker compose up -d db                 # tests use a throwaway database on the compose Postgres
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run uvicorn app.main:create_app --factory --reload --port 8030   # outside Docker
```

**Web** (`web/`, React + TypeScript + Vite):

```bash
cd web
npm install
npm run dev          # http://localhost:5173, proxies /api to localhost:8030
npm test             # unit tests (Vitest)
npm run e2e          # Playwright against the compose stack on :3030
                     # (first time: npx playwright install chromium)
```

**Check the LLM gateway** (do this before Phase 4). Set `PORTAL_LLM_*` in `.env`, then:

```bash
cd api && uv run python scripts/llm_smoke.py
```

It checks that your LiteLLM proxy serves Claude through the Messages API with tool use and
streaming, plus embeddings. Admin → Connectors → **Test connection** runs a shorter check on the
configured `llm` connector.

## Layout

```
api/                 one codebase, two images (Dockerfile targets `api` and `agent`):
                     FastAPI app + background jobs (app/worker.py), the agent (app/agent/,
                     `python -m app.agent`), Alembic migrations, tests,
                     scripts/llm_smoke.py, scripts/fake_jira.py,
                     scripts/seed_demo.py (dashboard demo data),
                     scripts/fake_llm.py, scripts/kb_backfill.py
deploy/connectors/   connector documents for docker compose
web/                 React SPA, served by nginx (which also proxies /api)
deploy/helm/         Helm chart (web + api + agent + ingress; migrations run in an initContainer)
local-dev/           kind cluster + Taskfile to run the chart locally
docs/                setup guides
.github/workflows/   CI: lint + unit tests (ruff, helm lint, pytest, tsc, Vitest); e2e and images run locally (npm run e2e, task up)
```

## Configuration

Every API setting is a `PORTAL_*` environment variable. See [.env.example](.env.example). In
Kubernetes, non-secret values go in `values.yaml → config`, and secrets go in the Secret named by
`existingSecret`.

**Production database and models:** AWS RDS for PostgreSQL (with pgvector) and Bedrock. Set
`database.*` in the Helm values (host, user, password Secret, `verify-full` TLS with the RDS CA
bundle) and the `llm` / `embeddings` connectors; [docs/aws-setup.md](docs/aws-setup.md) walks
through RDS, pgvector, RDS Proxy, the network path from on-prem, and Bedrock access.

Integrations are **connectors**: [docs/connectors.md](docs/connectors.md) lists every type, built
and planned, by category (also shown on Admin → Connectors). See PLAN.md §2 "Connectors": list them under
`values.yaml → connectors` (rendered into a ConfigMap, shown read-only in the UI, secrets through a
`secretRef` to a Secret you create), or add them in **Admin → Connectors** (secrets encrypted with
`PORTAL_CONNECTORS_ENCRYPTION_KEY`). Only the `llm` type exists so far; Jira and email still use
their `PORTAL_*` settings. The types so far are `llm` and `embeddings`. Admin → Memory adds
runbooks, docs and service notes to what the assistant knows, next to the reviewed ticket fixes.
