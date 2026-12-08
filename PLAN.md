# devops-portal: Plan

> Status (2026-12-07): **Phases 0–4 are built.** Open questions in §7 use their defaults until
> answered. `local-dev/` runs the Helm chart on a kind cluster (`task up`), and CI does the same.
> Name is a working title; renaming later only touches the repo, the chart and the UI title.

An internal portal where teams sign in with Entra SSO and open tickets with the DevOps team: bugs,
feature requests, new services, problems. Each ticket type has its own form. The team gets an email
and an in-app alert, works the ticket through a fixed workflow under SLA timers, and leads see a
metrics dashboard. An AI assistant suggests known fixes from past tickets before a ticket is filed,
and a read-only diagnosis agent investigates new tickets and proposes a fix for a human to apply.

---

## 1. Decisions so far

| Area | Decision |
|---|---|
| Users | Internal teams, **single Entra tenant** |
| System of record | **The portal owns tickets** (own DB). A Contributor can push a ticket to **Jira** (optional) |
| Stack | **FastAPI (Python) + React/TypeScript (Vite) + Postgres** (+ pgvector) |
| Hosting | **Kubernetes, on-prem**, Helm chart. AWS for managed services (RDS, Bedrock, SES) |
| Database | **AWS RDS for PostgreSQL 16** for everything: app data **and** the assistant's memory (**pgvector**, HNSW). Reached from on-prem over VPN/Direct Connect; TLS `verify-full`. Local dev: a pgvector Postgres container/pod. See `docs/aws-setup.md` |
| Roles | **Entra App Roles**: `Admin`, `Contributor` (DevOps team). Anyone else who signs in is a `User` (client) |
| Forms | **Admin form builder**: ticket types and their fields are edited in the UI and versioned |
| Visibility | A User sees **their own tickets and their team's** |
| Alerts | **Email (AWS SES) + in-app notifications** |
| Workflow | Fixed: `New → Triaged → In Progress ⇄ Waiting on User → Resolved → Closed`, plus `Rejected` / `Duplicate`. Closing requires a **resolution category + root cause** |
| SLA | **P1–P4 with response and resolution timers**, breach warnings, compliance on the dashboard |
| Assignment | **Admin/lead assigns** + **self-assign ("Take it")** |
| Ticket view | Public comment thread, internal notes, attachments, watchers/CC, Jira link |
| LLM | **Bedrock (Claude), most likely through the LiteLLM proxy**; direct Bedrock is the alternative (an `llm` connector setting, AWS keys from a Secret or IAM Roles Anywhere). The Anthropic API also works |
| Embeddings | **Bedrock Titan Text Embeddings V2** (1024 dims), via LiteLLM or directly: an `embeddings` connector, configured separately from the chat model |
| Bot knowledge | **Memory**: reviewed summaries of resolved tickets, plus runbooks, docs and service notes admins add (RAG over pgvector) |
| Bot placement | **While filling the ticket form** (before submit) + **floating chat icon** on every page |
| Agent | **Diagnose + propose, plus write actions: open pull requests (Bitbucket, Azure DevOps / Azure Repos) and trigger Jenkins pipelines.** Decided: each action's **`approvalMode`** is configurable: `required` (default: the agent drafts the PR or run as a proposed action and nothing is created, pushed or triggered until a Contributor clicks Approve) or `auto` (runs at once, shown on the ticket with an undo/cancel link where possible). Set per connector, per action type (`open_pr`, `trigger_job`) and optionally per repo/job; most specific wins, absent = `required`. In both modes: allowlists, PRs only from the agent's own branch, never merges, full audit log, rate limits, kill switch. See §4 "Write actions" |
| Agent reads | Kubernetes (on-prem clusters), **Jenkins + Argo CD**, **Prometheus/Grafana/Loki, Elastic/OpenSearch, CloudWatch**, AWS resources (read-only) |

---

## 2. Architecture

```
 Browser (React SPA, MSAL login)
   │  Bearer token (Entra, aud = api://devops-portal)
   ▼
 ┌──────────────── Kubernetes namespace: devops-portal ─────────────────┐
 │  web (nginx, SPA,  ──/api──►  api (FastAPI, N replicas)              │
 │   proxies /api)                • REST, SSE (notifications, chat)     │
 │                                • background jobs loop (in-process):  │
 │                                  email, SLA timers, auto-close,      │
 │                                  Jira sync, KB summaries/embeddings  │
 │                                  (or `worker`: backgroundJobs=separate)│
 │                                      │  ▲                            │
 │                                      ▼  │ LISTEN/NOTIFY              │
 │                        Postgres 16 + pgvector (data, queues, vectors)│
 │                                      ▲  │                            │
 │                                      │  ▼  only shared channel       │
 │  agent (own image + ServiceAccount; no Service, no ingress)          │
 │   • diagnosis runs (SKIP LOCKED) ──► connectors ──► k8s, Argo CD,    │
 │   • approved changes / undos                       Jenkins, Prom/Loki│
 │   • "Test connection" for its connectors           ES, CloudWatch/AWS│
 │   holds the agent connectors' Secrets              Nexus IQ, Bitbucket│
 │                                                    Azure DevOps      │
 └───────────────────────────────────────────────────────────────────────┘
        │                  │                      │
   LiteLLM proxy      AWS SES (email)       S3 / MinIO (attachments)
   → Bedrock Claude
```

**Postgres only, no Redis.** Postgres also serves as the job queue (Procrastinate), the pub/sub for
live notifications (LISTEN/NOTIFY, which works across API replicas) and the vector store
(pgvector). The cluster runs one fewer stateful service. If you'd rather use Redis + Celery/arq,
that is an easy swap now and harder later.

### Tech choices

- **api/**: Python 3.12, uv, FastAPI, SQLAlchemy 2 (async) + Alembic, Pydantic v2, Procrastinate
  (jobs and periodic tasks), boto3 (SES, S3, CloudWatch), `anthropic` SDK, pytest. Lint with ruff.
- **web/**: React + TypeScript + Vite, `@azure/msal-browser` (loaded only in Entra mode),
  TanStack Query, React Router, Tailwind v4, Recharts for the dashboard, Vitest + Playwright.
- **deploy/**: Dockerfiles, `docker-compose.yml` for local dev (Postgres+pgvector, MinIO, Mailpit
  for catching email, api, worker, web), Helm chart for k8s (api, worker, web, migration Job,
  Ingress, ExternalSecret/Secret refs), ready for Argo CD.

### Auth & roles

- One Entra app registration with an exposed API scope (`access_as_user`) and two **App Roles**:
  `Admin`, `Contributor`. Assign Entra groups to the roles (e.g. `DevOps-Team` → Contributor). The SPA
  signs in with auth-code + PKCE. The API validates the JWT (JWKS, issuer, audience) and reads
  `oid`, `name`, `preferred_username` and `roles`.
- No role claim means **User**. Roles are re-read from every token, so a change in Entra takes
  effect at the next sign-in.
- **Team**: taken from the user's Entra `department` (read via Microsoft Graph when they sign in).
  Admins can rename or merge teams in the portal → *open question 1*.
- **Dev mode** (`AUTH_MODE=dev`): a "sign in as…" picker so the app runs locally without Entra.
  The API refuses to start with dev auth when `ENV=production`.

### Ticket forms (admin form builder)

- A **ticket type** (Bug, Feature, New Service, Problem, and whatever admins add later) has a
  **form version**: an ordered list of fields (`text`, `textarea`, `select`, `multiselect`, `number`,
  `date`, `checkbox`, `service`, `environment`, `user`, `file`) with `required`, `options`, help text
  and simple conditional display (`show if field X = Y`).
- Every type always has the fixed fields title, description, priority (suggested, a Contributor
  can change it) and service.
- Editing a form creates a new version. A ticket keeps the version it was filed with, so old tickets
  always render correctly. The server validates submissions against that version.
- Admins also set per type: default assignee, whether the agent runs automatically, and whether
  the pre-submit assistant is shown.

### Data model (core tables)

`users`, `teams`, `services` (service catalog: name, owner team; later also where it runs, see §4),
`ticket_types`, `form_versions`, `tickets` (number like `OPS-1042`, type, form version, field values
JSONB, status, priority, requester, team, service, assignee, SLA due/paused times, resolution
category, root cause, resolution notes, Jira key), `ticket_events` (every change, which is both the
timeline and the source of the metrics), `comments` (public / internal), `attachments`, `watchers`,
`notifications`, `sla_policies`, `resolution_categories`, `kb_entries` (resolution summary +
embedding + `shareable`), `chat_sessions` / `chat_messages`, `ai_suggestions` (deflection tracking),
`agent_runs` / `agent_steps`, `settings`.

### Notifications & SLA

- **Events → recipients**: new ticket → DevOps team list (or the type's default assignee);
  assigned → the assignee; public comment / status change → requester and watchers; internal note
  → assignee and contributors watching; SLA at 75% → assignee; SLA breached → assignee and Admins.
- Delivery: an in-app bell (live over SSE) plus email through **SES** (Jinja templates, link to
  the ticket). Users can mute email per event type. Locally, Mailpit catches all email.
- **SLA**: each priority has a first-response and a resolution target. The clock **pauses in
  `Waiting on User`**. A business-hours calendar is supported but starts as 24/7 → *open questions
  2–3*. A worker checks timers every minute.

### Jira (optional per ticket)

A Contributor clicks **Create Jira issue**, picks a project/issue type (mapping configured by an
admin), and the portal creates the issue, stores the key, and shows its live status, which a worker
syncs every few minutes. Pasting an existing Jira key to link it also works. → *open question 4*
(Cloud vs Data Center).

### Connectors (integrations as configuration)

**The full list of connector types, built and planned, is in [docs/connectors.md](docs/connectors.md)**
(the same catalog drives Admin → Connectors, grouped by category, with planned types shown as
disabled "Planned (Phase N)" cards).

Integrations aren't hard-coded settings: each is a **connector** of a registered **type**
(`api/app/connectors/`). A type declares a pydantic config schema, which fields are secrets, whether
it can write anything (`writes`), and a `test()` health check; the admin UI builds its form from
the schema. Connector documents are Kubernetes-object shaped, so they can become a real CRD later:

```yaml
apiVersion: portal.devops/v1alpha1
kind: Connector
metadata: {name: llm}
spec:
  type: llm
  enabled: true
  config: {provider: litellm, base_url: https://litellm.example.internal, model: claude-opus-5-5}
  secretRef: {name: devops-portal-llm, keys: {api_key: api-key}}
```

- **Sources, merged at startup and on change** (the API re-checks every 10 s, the worker every
  pass): (1) **Git**: `values.yaml → connectors` is rendered into a ConfigMap mounted into the api
  and worker; read-only in the UI ("Managed in Git"); (2) **UI**: Admin → Connectors, stored in the
  `connectors` table; (3) **env** (deprecated): the old `PORTAL_LLM_*` settings act as an implicit
  `llm` connector when no other exists. A name defined in Git hides a UI connector with that name.
- **Secrets** are never in values or in the database in plaintext. Git connectors name a k8s
  Secret in `secretRef` (mounted at `/etc/portal/secrets/<name>/<key>`); UI connectors' secrets are
  encrypted with a Fernet key from the existing Secret (`PORTAL_CONNECTORS_ENCRYPTION_KEY`). The API
  only ever says whether a secret is set.
- **Types today:** `llm` (LiteLLM proxy / Anthropic / Bedrock, model aliases per feature) and
  `embeddings` (LiteLLM / Bedrock / OpenAI-compatible; model, dimension, batch size). Without an
  `embeddings` connector the `llm` connector's `embedding_model` is used; without either, memory
  search falls back to Postgres full-text search. **Next:** `jira` and `email` (SMTP/SES) move here from their `PORTAL_*` settings; the
  Phase 5 read-only adapters (`kubernetes`, `argocd`, `jenkins`, `prometheus`, `loki`,
  `elasticsearch`, `cloudwatch`, `aws`, `nexus_iq`) are added as connector types.
- **Write-capable types (Phase 5):** `bitbucket`: **self-hosted Data Center first** (REST 1.0, an
  HTTP access token or a service account's PAT, `PROJECT/repo` slugs), Cloud later; `azure_devops`:
  **both Azure DevOps Services and on-prem Azure DevOps Server / TFS**: a collection URL (e.g.
  `https://tfs.example/tfs/DefaultCollection` or `https://dev.azure.com/<org>`), project, a PAT,
  and an `api_version` setting because older servers only accept older REST API versions (yours,
  Azure DevOps Server 2019 Update 1 / `2019 Update 1`, gets `5.1`); and
  `jenkins` gains
  write tools (trigger a job with parameters, per-job allowlist). Each type declares its **read and
  write tools**; write tools are off unless enabled in the connector's config, which also holds
  the allowlists and the `approvalMode` settings (§4). The Connectors page shows the effective mode
  per action.

### Dashboard (Contributors + Admins)

- **Volume**: opened vs closed over time, current backlog by status, ticket type, team, service and priority.
- **Why**: resolution categories and root-cause breakdown, top recurring problems (clusters of
  similar tickets via embeddings), reopen rate.
- **Speed**: time to first response (MTTA) and time to resolve (MTTR), SLA compliance per priority,
  aging tickets, time spent in each status.
- **People**: who is working on what right now, open load per assignee, tickets closed per person.
- **AI**: assistant deflection rate ("this solved it"), agent diagnoses run / rated helpful.
- Filters: date range, type, team, service, priority, assignee. CSV export.

---

## 3. AI assistant (chatbot)

**LLM access.** The official `anthropic` Python SDK pointed at the **LiteLLM proxy's
Anthropic-compatible `/v1/messages` endpoint** (base URL = proxy, key = a LiteLLM virtual key). The
proxy routes the model alias to Bedrock. One setting switches the provider:
`LLM_PROVIDER=litellm | anthropic | bedrock`. The same code runs in all three cases because they
all speak the Messages API. Default model: Claude Opus 5.5 (`claude-opus-5-5`, through whatever
alias your proxy defines). The model is set per feature, so the chat widget can use a cheaper
model if you want → *open question 8*.

**Embeddings.** Claude has no embeddings API, so embeddings go through the proxy's `/embeddings`
endpoint to a Bedrock embedding model (e.g. Titan Text Embeddings V2, 1024-dim) and are stored in
pgvector. Changing the embedding model triggers a re-embed job.

**Knowledge = curated resolution summaries, not raw tickets.** When a ticket is closed, the worker
drafts a short *problem → cause → fix* summary. The closing Contributor can edit it and untick
"shareable". Only shareable summaries reach the client-facing bot. This keeps internal notes and
other teams' details out of answers, and keeps the bot's quality up. Contributors see
everything.

**Where it appears**
1. **In the ticket form**: once the user has typed a title and description, the panel shows
   "This looks like a known issue: try …" with the matching past fixes. **This solved it** →
   no ticket is created and a deflection is recorded. **I still need help** → they continue, and the
   suggestion is attached to the ticket for the team.
2. **Floating chat icon** (bottom-right, every page): streamed chat over the same knowledge. It can
   point to the right ticket type and turn the conversation into a prefilled ticket draft.

**Guardrails**: the bot is scoped to DevOps support. Ticket text is treated as data, not
instructions. The bot does not answer from knowledge it doesn't have ("I don't know, open a
ticket"). Rate limits per user. Token usage is logged per call for cost tracking. A `refusal` stop
reason is handled gracefully, with a configurable fallback model.

**Cold start**: with few resolved tickets the bot has little to draw on. If there's history in Jira
or elsewhere, we can import it → *open question 10*.

---

## 4. Diagnosis agent (read-only)

**What it does.** For eligible tickets (per-type setting, e.g. Problem/Bug with a service and
environment), or when a Contributor clicks **Run diagnosis**, the agent investigates with read-only
tools and posts an **internal note** containing: summary, evidence (the actual log lines, metrics and
events it found), likely root cause, confidence, proposed fix steps and their risk. Contributors
rate it 👍/👎 and can edit it and share it with the requester. **Diagnosing never changes
anything**; the only changes are the write actions in "Write actions" below (pull requests,
Jenkins runs), gated by `approvalMode`.

**Service catalog is the key.** For each service, an admin records where it lives: cluster +
namespace + deployment, Argo CD app, Jenkins job(s), Prometheus labels, Loki/ES index or query,
CloudWatch log group, AWS resource IDs. The agent starts from the ticket's service, so it knows
where to look instead of searching everywhere.

**How it runs.** It is a tool-use loop on the Messages API, run by the agent container. It is self-hosted
because the tools need network access to on-prem clusters and Jenkins, and because Anthropic's
hosted Managed Agents isn't available through Bedrock. Adaptive thinking, a per-run limit on tool
calls and time, a cancel button, and one run per ticket at a time.

**Tools** (each is an adapter with its own read-only credentials):

| Tool | Reads | Limits |
|---|---|---|
| `k8s_*` | pods, events, deployments/rollouts, container logs, for each on-prem cluster | read-only ClusterRole **without `secrets`**; log tail capped |
| `argocd_app_status` | sync/health, last sync result, diff summary | read-only account |
| `jenkins_build` | job/build status, console tail of failed builds | read-only user/token |
| `prometheus_query` | PromQL instant/range, firing alerts | range/step caps |
| `loki_query` | LogQL | line cap, time-window cap |
| `search_logs` (ES/OpenSearch) | log search | index allowlist, size cap |
| `cloudwatch_*` | Logs Insights, metrics | read-only IAM role |
| `aws_describe` | allowlisted `Describe*/List*/Get*` calls only | explicit service/operation allowlist |
| `similar_tickets`, `get_ticket`, `service_info` | portal data | — |

**Safety**: tool output is redacted (tokens, keys, connection strings) and truncated before it
reaches the model. Every tool call (arguments + truncated result) is stored in `agent_steps` and
viewable on the ticket. Logs and ticket text are untrusted input: the read-only tools can't change
anything, and the write tools (below) only open PRs on the agent's own branch or start allowlisted
jobs, behind `approvalMode`. Admins have a kill switch. The tool registry marks each tool
read/write.

### CVE triage (Sonatype Nexus IQ)

Jenkins pipelines scan images and packages with Nexus IQ, and a policy failure leaves developers
with a CVE list and no idea who should fix what. The agent reads the report and sorts every finding
by who has to act.

**Tools** (read-only, a user token with read access only):

| Tool | Reads |
|---|---|
| `nexus_iq_application` | look up the application by its public ID (from the service catalog) |
| `nexus_iq_report` | the latest scan's policy violations and vulnerability report for that application (or a specific report from the build) |
| `nexus_iq_remediation` | the component remediation endpoint: the suggested non-violating version for a component |
| `jenkins_build` (existing) | the Nexus IQ report link and summary from the failed build's console/report |

**Classification per finding:**
- **Developer fix.** A direct dependency: bump it to the remediation version. A transitive one:
  bump the parent dependency that pulls it in.
- **DevOps.** An OS package or a layer that comes from the base image: update or rebuild the base
  image (the note names the image and tag).
- **No fix available.** Tell the developer to contact their project's cyber security, with the CVE,
  severity, affected component and any waiver or mitigation hint from the report.

**Output** is an internal note grouped by owner (developer / DevOps / security) with suggested next
steps. It never changes anything and never creates waivers. The service catalog gets a **Nexus IQ
application ID** per service. Optionally a **"Security / CVE" ticket type** with fields for the
Jenkins build URL and the Nexus IQ application.

### Write actions (pull requests, Jenkins runs)

The agent can do more than read: it can **open pull requests** in Bitbucket or Azure Repos and
**trigger Jenkins jobs**. That makes prompt injection matter more, so writes are fenced in:

- **The tool registry marks every tool read or write.** Write tools exist only when the connector
  enables them, and only for allowlisted repos (with a target branch) and Jenkins jobs (with
  allowed parameters and values).
- **`approvalMode`** decides what happens when the agent calls a write tool:
  - `required` (the default): the call becomes a **proposed action** on the ticket (the PR title,
    description and diff, or the job and its parameters), visible to Contributors. Nothing is
    created, pushed or triggered until a Contributor clicks **Approve**; then the agent runs it
    with the connector's credentials. Reject discards it.
  - `auto`: the action runs immediately and appears on the ticket as an executed action, with an
    **undo/cancel** link where the target supports it (decline/close the PR and delete its branch,
    abort the build).
  - Set in the connector spec (Helm values or Admin → Connectors) **per connector, per action type
    (`open_pr`, `trigger_job`) and optionally per repo or job** in the allowlist. The most specific
    setting wins; when nothing is set the mode is `required`.
- **In both modes:** PRs come only from a branch the agent creates (`portal/<ticket-key>-...`); it
  never pushes to protected or default branches, never merges, and never approves its own PR. PR
  titles and descriptions carry the ticket key and a link back. Per-connector rate limits. Every
  proposal, approval, execution and undo is in `agent_steps` with who approved it. The admin
  **kill switch** stops all write actions and forces every mode back to `required`.
- **CVE triage ties in:** for a developer-fixable CVE (§4 "CVE triage"), the agent can propose a PR
  that bumps the dependency (or its parent) to the remediation version, and a Jenkins rebuild to
  re-scan.

---

## 5. Phases

Each phase ends with something you can run and click through. Tests run in every phase
(pytest against a real Postgres, Vitest, and Playwright for the main flows). LLM calls are mocked in
unit tests.

### Phase 0: Foundations ✅
- Repo layout (`api/`, `web/`, `deploy/helm/`, `docs/`), docker compose, CI (lint, test, build images).
- FastAPI skeleton, Alembic, health endpoints. React shell with layout and routing.
- Entra auth (MSAL + JWT validation + App Roles) **and** dev-auth mode. Role guards on API and UI.
- `docs/entra-setup.md`: step-by-step app registration for you or IT.
- **LiteLLM smoke script**: confirms the proxy serves `/v1/messages` (tool use + thinking) and
  `/embeddings` with your aliases. This is the main risk to clear early.
- Helm chart skeleton that deploys the empty app.
- **Done when:** `docker compose up` → sign in (dev mode, then Entra) → see your name and role.

### Phase 1: Ticketing core ✅
- Ticket types + admin **form builder** (versioned) + dynamic form renderer.
- Create / list / view tickets, workflow transitions with rules (close requires category + root
  cause), priority, assignment (assign + "Take it"), public comments, internal notes, attachments
  (S3/MinIO, presigned, size/type limits), watchers, full timeline, search and filters.
- Visibility: own + team for Users, everything for Contributors/Admins.
- Admin pages: ticket types/forms, resolution categories, services, teams.
- **Done when:** a User files a "New Service" request with its own form, a Contributor takes it,
  they talk in comments, it's closed with a reason, and the timeline shows all of it.
- *As built:* `web/e2e/tickets.spec.ts` runs exactly this flow. Attachments can use a local
  volume/PVC or S3/MinIO (`PORTAL_STORAGE_BACKEND`), which leaves open question 5 open. Teams come
  from the Entra department via Graph when `PORTAL_GRAPH_CLIENT_SECRET` is set; admins can
  override any user's team. Root cause is internal; the requester sees the category and a note.

### Phase 2: Notifications, SLA, Jira ✅
- In-app notifications (SSE bell) + SES email + user email preferences.
- SLA policies, timers, pause in Waiting on User, 75%/breach alerts, SLA badges in lists.
- Jira: create issue from ticket, link existing, status sync.
- **Done when:** filing a P1 alerts the team by email and bell, the SLA countdown shows, and a
  breach notifies admins. A Jira issue can be created and its status shows on the ticket.
- *As built:* `web/e2e/notifications.spec.ts` checks all of that, including a real one-minute
  breach. Differences from the plan:
  - The worker is a plain loop over Postgres (outbox + advisory locks) instead of Procrastinate.
  - The SLA clock is 24/7 only (open question 2 is still at its default).
  - Jira is **Data Center** only (PAT auth, REST v2).
  - **SES is implemented but mocked**: tested with botocore's Stubber, never run against AWS.
    Local email goes to Mailpit. Local Jira is a fake (`api/scripts/fake_jira.py`).
  - Resolved tickets auto-close after 7 days (`PORTAL_AUTO_CLOSE_DAYS`).

### Phase 3: Dashboard ✅
- Everything in §2 "Dashboard", backed by `ticket_events`, with filters and CSV export.
- **Done when:** a seeded demo dataset renders every chart and the numbers match hand-checked SQL.
- *As built:* `GET /api/dashboard/{volume,why,speed,people,options}` and
  `GET /api/dashboard/export/{table}.csv` (Contributor/Admin), computed in
  `api/app/services/metrics.py`. `api/tests/test_dashboard.py` checks every metric against a
  hand-built dataset (and a few against hand-written SQL); `web/e2e/dashboard.spec.ts` checks the
  page. `scripts/seed_demo.py` makes the demo dataset. No schema change was needed.
  Definitions and differences from the plan:
  - **Flow vs snapshot.** The date range applies to flow numbers (opened, done, MTTA, MTTR, SLA,
    reasons, reopen rate, time in status, closed per person). Backlog, aging, open load and
    "working on now" are always *right now*; the other filters still apply. Days are UTC;
    ranges over 45 days are bucketed by week.
  - **Done** = moves into resolved, rejected or duplicate (a ticket resolved twice counts twice).
    **MTTA/MTTR** are wall-clock (MTTR includes waiting on the requester), shown as median,
    average and 90th percentile. **SLA compliance** = met / (met + missed) over tickets opened in
    the range; paused and still-running clocks count as pending, rejected/duplicate ones are left
    out (same rules as the ticket page).
  - **"Top recurring problems"** is a simple service × resolution-category ranking plus the
    latest root causes; embedding clusters wait for Phase 4. The **AI tiles** wait for Phase 4 too.
  - Filters are single-value (one type, team, service, priority or assignee at a time).

### Phase 4: AI assistant ✅
- LLM client (`litellm | anthropic | bedrock`), embeddings, resolution-summary drafting on close
  with review/shareable flag, backfill job.
- Pre-submit suggestions in the form, floating chat widget (streaming), "turn chat into ticket".
- Deflection + feedback tracking, AI tiles on the dashboard.
- **Done when:** after closing a ticket about X, a new user typing a similar problem sees the known
  fix before submitting, and "this solved it" shows up as a deflection.
- *As built:* `web/e2e/assistant.spec.ts` runs exactly that flow on the compose stack.
  `api/app/services/assistant.py` holds the prompts and guardrails, `api/app/routes/assistant.py`
  the endpoints, `api/app/worker.py` the draft and embed jobs. Differences from the plan:
  - **No real LLM was used yet.** No credentials were available, so everything runs against
    `api/scripts/fake_llm.py`, a deterministic stand-in for the LiteLLM proxy (Messages API with
    streaming and tool use, `/embeddings`). Compose, kind and the tests use it; `llm_smoke.py`
    passes against it. Point the `llm` connector at the real proxy (or set `PORTAL_LLM_*` in
    `.env`) and run `scripts/llm_smoke.py` to check the real thing.
  - **Connectors** were added (§2): the LLM is configured as an `llm` connector (Git, UI or the
    deprecated env settings) instead of only `PORTAL_LLM_*`.
  - Summaries are drafted when a ticket is **resolved** (not closed), so the resolver reviews them
    while the fix is fresh. Statuses: pending → draft → approved (or failed after 6 tries). Only
    approved entries are used; Users only get shareable ones. Re-resolving after a reopen drafts
    again unless the summary was already approved.
  - **Backfill** is a script (`scripts/kb_backfill.py [--approve]`), not an automatic job, so
    history doesn't silently spend tokens. The demo data was backfilled with `--approve`.
  - The **embedding column has no fixed dimension**: rows store the model and dimension that
    embedded them, only matching vectors are compared, and the worker re-embeds when either
    changes. Each (model, dimension) gets a partial **HNSW** index (cosine) on
    `embedding::vector(n)`, built the first time that model embeds. Without an embedding model,
    lookups fall back to Postgres full-text search.
  - Later on the `rds-bedrock` branch: the knowledge base became **memory** (`source`: ticket_fix,
    runbook, doc, service_note, manual; Admin → Memory), embeddings got their own connector type,
    and the database settings and chart gained RDS support (`docs/aws-setup.md`).
  - **Refusals**: the portal retries once on `fallback_model` (client-side, so it works through any
    proxy) and otherwise answers "I can't help with that here, please open a ticket".
  - The pre-submit lookup is retrieval only (no generation); the chat generates from the top
    entries. Per-person limit: 60 chat messages + lookups per hour. Every call is logged in
    `llm_usage` (tokens per feature, shown on the dashboard).
  - AI tiles: deflections, deflection rate, chat questions, helpful rate, knowledge-base size and
    LLM usage. The type filter applies to lookups; the other filters describe tickets and don't.

### Phase 5: Diagnosis agent (in progress)

**Slice 1 done (framework + `kubernetes` + run UI):** `agent_runs` / `agent_steps` (every model
turn and tool call, with timings), the tool-use loop in the worker (background tasks, at most
`PORTAL_AGENT_CONCURRENCY` at once, 15 tool calls / 300 s budget, then it must answer), service
infra mappings (`services.infra`, validated), the read-only `kubernetes` connector type and
chart RBAC (`agent.kubernetes`), redaction + truncation of all tool output, the Diagnosis card on
the ticket (live steps, result as an internal note, rating, share an edited version with the
requester, stop), per-type auto-run, the Diagnosis agent page with the admin kill switch.
Write tools don't exist yet; the loop refuses any tool marked `writes`.

- Service catalog infra mappings, adapters (k8s → Argo CD → Jenkins → Prometheus/Loki → ES →
  CloudWatch/AWS, in that order, each a read-only **connector type**, §2 Connectors, enabled per
  connector instead of a feature flag), agent loop, run UI on the ticket
  (live steps, result note, rating, share with requester), per-type auto-run setting.
- **Done when:** a ticket for a service with a crash-looping pod produces a diagnosis that cites
  the pod events and log lines and proposes a fix, with every tool call visible in the run log.
- **CVE triage from Nexus IQ** (§4), after the Jenkins adapter, as its own `nexus_iq` connector type.
  **Done when:** a ticket linked to a failed Jenkins build with a Nexus IQ policy failure produces
  a note that sorts each CVE into developer / DevOps / security, with the fix version or the
  base-image action.
- **Write actions** (§4 "Write actions"), after the read-only adapters, each behind its own feature
  flag: proposed-action UI on the ticket with Approve/Reject, `approvalMode` resolution, the
  `bitbucket` and `azure_devops` connector types, Jenkins triggers, undo/cancel for `auto`.
  **Done when:** a CVE ticket produces a dependency-bump PR in Bitbucket or Azure Repos, linked on
  the ticket, after a Contributor approves it (and, with `auto` configured for that repo, without
  the approval step, with a working "close PR" undo); and an approved Jenkins rebuild runs and its
  result shows on the ticket.

**As built: three containers** (web, api, agent; `split-containers`). The api runs the
background jobs as an in-process loop by default (`api.backgroundJobs.mode: inprocess`; `separate`
brings back a `worker` Deployment of the api image). The agent is its own image (Dockerfile target
`agent`: no web server, no migrations) and Deployment (`python -m app.agent`) with its own
ServiceAccount: it runs diagnoses, makes approved changes and their undos, and answers "Test
connection" for its connector types. The api and the agent share only Postgres (status columns +
SKIP LOCKED; the api waits briefly for the outcome). The chart mounts the agent connectors'
Secrets and the cluster read token in the agent pod only; optional NetworkPolicies (api: ingress
from web/ingress controller only; agent: no ingress). `api/tests/test_helm_chart.py` checks the
split.

### Phase 6: Production hardening
- Helm prod values, Argo CD Application, secrets (ExternalSecrets / your secret store), Postgres
  backups, the portal's own `/metrics` + structured logs, rate limits, security review (authz on
  every endpoint, attachment handling, prompt-injection paths), load test.
- **Done when:** deployed to a staging namespace via Argo CD with real Entra sign-in.

**Later / not in this plan:** reply-by-email, Teams/Slack alerts, configurable workflows per type,
write actions beyond PRs and Jenkins runs (e.g. kubectl runbooks), client-side "similar tickets"
before submit for duplicates.

---

## 6. What I'll need from you

| When | What |
|---|---|
| Phase 0 | Entra **app registration** (I'll write the guide). Tenant admin consent if we read `department` via Graph. Which groups map to Admin/Contributor |
| Phase 0 | **LiteLLM**: proxy URL, a virtual key, the Claude model alias(es) and an embeddings alias on Bedrock |
| Production | **RDS**: the endpoint (and the instance endpoint if you put RDS Proxy in front), PostgreSQL version (16 recommended), the database name, an app user + password (in a Secret), and either a user with `rds_superuser` to run `CREATE EXTENSION vector` once or the extension pre-created; the RDS CA bundle (`global-bundle.pem`) in a ConfigMap; the **network path** from the on-prem cluster to the VPC (VPN/Direct Connect, security group for 5432, private DNS) |
| Production | **Bedrock**: the region; model access for **Claude Opus 5.5** (+ the fallback model) and **Titan Text Embeddings V2**; the LiteLLM aliases for both, or for direct Bedrock the AWS credentials approach (IAM Roles Anywhere, or access keys in a Secret) with `bedrock:InvokeModel*` on those models |
| Phase 1 | Attachment storage: S3 bucket + creds, or in-cluster MinIO |
| Phase 2 | **SES**: region, verified sender (domain or address), IAM credentials. Out of the SES sandbox for production |
| Phase 2 | **Jira**: Cloud or Data Center, URL, service-account token, project keys |
| Phase 5 | Read-only access per system: kubeconfig/SA per cluster, Argo CD token, Jenkins token, Prometheus/Loki/ES endpoints + creds, AWS read-only role, and network reach from the portal's namespace to all of them |
| Phase 5 | **Bitbucket Data Center** (recent, exact version TBC): its URL; an HTTP access token (project/repo scoped) or a service account PAT that can create branches and PRs on the in-scope repos |
| Phase 5 | **Azure DevOps Server 2019 Update 1** (`2019 Update 1`): the collection URL, project(s), and a PAT with Code (read & write) scope |
| Phase 5 | **Jenkins** (write): a user/token with Build permission on the allowlisted jobs only; which jobs and parameters are allowed |
| Phase 5 | **Nexus IQ**: server URL and version, a read-only user token, how Nexus IQ application IDs map to services, a redacted sample report, who owns the base images, and the cyber security contact per project |

---

## 7. Open questions (I'll use the defaults unless you say otherwise)

1. **Team source**: Entra `department` (default) vs Entra groups vs teams managed only in the portal?
2. **SLA hours**: 24/7 (default) or business hours (Sun–Thu or Mon–Fri? holidays?).
3. **SLA targets** (default proposal): P1 15 min / 4 h · P2 1 h / 1 business day · P3 4 h / 3 days ·
   P4 1 day / 10 days (first response / resolution).
4. **Jira**: Cloud or Data Center?
5. **Attachments**: AWS S3 or in-cluster MinIO (on-prem)?
6. **Repo & CI**: GitHub (personal or company) with GitHub Actions, or your Jenkins + a Jenkinsfile?
   Deploy via Argo CD either way.
7. **UI language**: English only (default, strings kept translatable)?
8. **Models**: Claude Opus 5.5 for everything (default), or a cheaper alias for the chat widget?
9. **Data policy**: is ticket content OK to send to Bedrock in your AWS account? (Usually yes;
   worth confirming with security.)
10. **History import**: is there an existing ticket history (Jira, email, a sheet) to seed the
    assistant's knowledge?
11. **CVE triage, base image vs app layer**: where does that split come from? Nexus IQ's
    container scan data, or image layer / Dockerfile information (e.g. the `FROM` line)?
12. **Connectors as a real CRD**: the documents are already `kind: Connector` objects. Keep them
    in the chart's ConfigMap (default), or install a CRD plus an operator/controller that the
    portal watches, so they can be managed with kubectl and Argo CD like any other object?
13. **Bitbucket**: self-hosted **Data Center**, a recent version (exact version still unknown). The
    plan assumes REST API 1.0 and HTTP access tokens, which recent Data Center versions have.
14. **Write-action scope**: which repos and Jenkins jobs are allowlisted at first, and should any
    start in `auto` mode?
15. ~~TFS / Azure DevOps Server version~~ **Answered:** `2019 Update 1` = Azure DevOps Server 2019
    Update 1, so the `azure_devops` connector defaults to REST `api_version` 5.1 (some endpoints
    `5.1-preview`), with PAT auth.

## 8. Main risks

- **LiteLLM compatibility**: if the proxy can't serve `/v1/messages` with tools and thinking for
  Bedrock Claude, we need a proxy upgrade or a direct Bedrock client. Checked in Phase 0.
- **Entra permissions**: app roles, group assignment and Graph consent may need IT/tenant admins.
- **Agent network reach**: the portal's namespace must reach every on-prem cluster, Jenkins and
  log store. Firewall work could be the long pole for Phase 5.
- **Prompt injection via logs/tickets**: limited by read-only tools, redaction, and human review
  before anything reaches a requester.
- **Write access widens the impact of prompt injection** (a manipulated ticket or log could steer
  a PR or a build). Mitigated by `approvalMode: required` by default, repo/job/parameter
  allowlists, branch-only PRs that are never merged by the agent, rate limits, the audit log and
  the kill switch.
