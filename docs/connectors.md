# Connectors

Every integration the portal talks to is a **connector**: a typed, configurable object instead of
hard-coded settings. This page lists all of them, built and planned. The same list drives
**Admin → Connectors**, where planned types show as disabled "Planned (Phase N)" cards.

**Where connectors are defined** (see PLAN.md §2 "Connectors"):

- **Git**: `connectors:` in the Helm values, rendered into a ConfigMap. Read-only in the UI
  ("Managed in Git"). Secrets come from a Kubernetes Secret named in `secretRef`.
- **Admin UI**: Admin → Connectors. Secrets are encrypted with `PORTAL_CONNECTORS_ENCRYPTION_KEY`
  and never shown again.
- A name defined in Git wins over a UI connector with the same name.

**Status**: **built** = configurable now · **settings** = works today through `PORTAL_*`
settings and becomes a connector next · **planned** = not built yet (the phase is in PLAN.md).

**Write tools** change something outside the portal. They are off unless the connector enables
them, only touch allowlisted repos/jobs, and follow `approvalMode`: `required` (default: a
Contributor approves each action on the ticket) or `auto` (runs at once, with undo/cancel where
possible). Set per connector, per action and per repo/job; the most specific setting wins.

| Category | Type | Status | Read tools | Write tools |
|---|---|---|---|---|
| AI | `llm` | built (Phase 4) | – | – |
| AI | `embeddings` | built (Phase 4) | – | – |
| Ticketing | `jira` | settings (Phase 2) | get_issue | create_issue (a person's click) |
| Notifications | `email` | settings (Phase 2) | – | – |
| Source control | `bitbucket` | planned (Phase 5) | get_file, list_commits, get_pull_request | open_pr |
| Source control | `azure_devops` | planned (Phase 5) | get_file, list_commits, get_pull_request | open_pr |
| CI/CD | `jenkins` | planned (Phase 5) | get_build, console_tail, nexus_iq_report_link | trigger_job |
| CI/CD | `argocd` | planned (Phase 5) | app_status | – |
| Observability | `prometheus` | planned (Phase 5) | query, query_range, alerts | – |
| Observability | `loki` | planned (Phase 5) | query_logs | – |
| Observability | `elasticsearch` | planned (Phase 5) | search_logs | – |
| Observability | `cloudwatch` | planned (Phase 5) | logs_insights, get_metric | – |
| Platform | `kubernetes` | planned (Phase 5) | get_pods, get_events, get_rollout, pod_logs | – |
| Platform | `aws` | planned (Phase 5) | describe | – |
| Security | `nexus_iq` | planned (Phase 5) | application, report, remediation | – |

---

## AI

### `llm`: LLM gateway (built)

Claude through your LiteLLM proxy, or Bedrock / the Anthropic API directly. Used by the
assistant (chat, ticket-fix summaries, chat-to-ticket drafts).

- **Config:** `provider` (litellm | anthropic | bedrock), `base_url`, `model`, `chat_model`,
  `fallback_model`, `effort`, `embedding_model` (fallback when there's no `embeddings`
  connector), `aws_region`
- **Secrets:** `api_key`; for direct Bedrock `aws_access_key_id`, `aws_secret_access_key`,
  `aws_session_token` (or IAM Roles Anywhere; see docs/aws-setup.md)

```yaml
connectors:
  - name: llm
    type: llm
    config:
      provider: litellm
      base_url: https://litellm.example.internal
      model: claude-opus-5-5
      fallback_model: claude-opus-4-8
      effort: low
    secretRef: { name: devops-portal-llm, keys: { api_key: api-key } }
```

### `embeddings`: Embedding model (built)

Turns memory (ticket fixes, runbooks, docs, notes) into vectors stored with pgvector.

- **Config:** `provider` (litellm | bedrock | openai), `base_url`, `model`, `dimensions`
  (Titan V2: 256, 512 or 1024), `batch_size`, `aws_region`
- **Secrets:** `api_key`, or the AWS keys for direct Bedrock
- Changing the model or dimension re-embeds memory and builds a new HNSW index.

```yaml
connectors:
  - name: embeddings
    type: embeddings
    config:
      provider: litellm
      base_url: https://litellm.example.internal
      model: titan-embed-v2        # or amazon.titan-embed-text-v2:0 with provider: bedrock
      dimensions: 1024
    secretRef: { name: devops-portal-llm, keys: { api_key: api-key } }
```

## Ticketing

### `jira`: Jira Data Center (settings → connector next)

Create a Jira issue from a ticket or link an existing one, and sync its status. Today:
`PORTAL_JIRA_BASE_URL`, `PORTAL_JIRA_BROWSE_URL`, `PORTAL_JIRA_TOKEN`,
`PORTAL_JIRA_DEFAULT_PROJECT` (docs/integrations.md).

- **Planned config:** `base_url`, `browse_url`, `default_project`, `default_issue_type`
- **Secrets:** `token` (a personal access token of a service account)

## Notifications

### `email`: Email via SMTP or SES (settings → connector next)

Today: `PORTAL_EMAIL_BACKEND`, `PORTAL_EMAIL_FROM`, `PORTAL_SMTP_*` (docs/integrations.md).

- **Planned config:** `backend` (smtp | ses), `from`, `smtp_host`, `smtp_port`, `smtp_starttls`,
  `aws_region`
- **Secrets:** `smtp_password`, or AWS keys for SES

## Source control

### `bitbucket`: Bitbucket Data Center (planned, Phase 5)

Your self-hosted **Bitbucket Data Center** first (a recent version, exact one to confirm; REST
API 1.0 with HTTP access tokens); Bitbucket Cloud later.

- **Read:** `get_file`, `list_commits`, `get_pull_request`
- **Write:** `open_pr`: from a branch the agent creates (`portal/<ticket-key>-...`), with the
  ticket key and a link back in the description. Never merges, never pushes to protected or
  default branches.
- **Config:** `base_url`, `repos` (allowlist of `PROJECT/repo` with the target branch),
  `approvalMode` (per connector / action / repo)
- **Secrets:** `token`: an HTTP access token (project or repo scoped) or a service account's
  personal access token with repository write

### `azure_devops`: Azure DevOps / TFS (planned, Phase 5)

Azure DevOps Services **and** on-prem Azure DevOps Server / TFS. Yours is **Azure DevOps Server
2019 Update 1** (build `2019 Update 1`), which speaks REST API **5.1** (a few endpoints only as
`5.1-preview`) and supports personal access tokens.

- **Read:** `get_file`, `list_commits`, `get_pull_request`
- **Write:** `open_pr` (same rules as Bitbucket)
- **Config:** `collection_url` (e.g. `https://tfs.example/tfs/DefaultCollection` or
  `https://dev.azure.com/<org>`), `project`, `api_version` (default `5.1` for your Server 2019
  Update 1; newer servers and Services can use 7.x), `repos` (allowlist), `approvalMode`
- **Secrets:** `pat` with Code (read & write) scope

## CI/CD

### `jenkins`: Jenkins (planned, Phase 5)

- **Read:** `get_build`, `console_tail` (failed builds), `nexus_iq_report_link`
- **Write:** `trigger_job`: only allowlisted jobs, only allowed parameters and values
- **Config:** `base_url`, `jobs` (allowlist with parameters), `approvalMode`
- **Secrets:** `user`, `api_token` (Build permission on the allowlisted jobs only)

### `argocd`: Argo CD (planned, Phase 5)

- **Read:** `app_status` (sync and health, last sync result, diff summary) · **Config:**
  `base_url` · **Secrets:** `token` (a read-only account)

## Observability

### `prometheus` (planned, Phase 5)

- **Read:** `query`, `query_range`, `alerts` (range/step caps) · **Config:** `base_url` ·
  **Secrets:** `bearer_token`

### `loki` (planned, Phase 5)

- **Read:** `query_logs` (line and time-window caps) · **Config:** `base_url`, `tenant` ·
  **Secrets:** `bearer_token`

### `elasticsearch`: Elasticsearch / OpenSearch (planned, Phase 5)

- **Read:** `search_logs` (index allowlist, size cap) · **Config:** `base_url`, `indices` ·
  **Secrets:** `api_key`

### `cloudwatch` (planned, Phase 5)

- **Read:** `logs_insights`, `get_metric` · **Config:** `aws_region`, `log_groups` ·
  **Secrets:** AWS keys of a read-only role (or IAM Roles Anywhere)

## Platform

### `kubernetes` (planned, Phase 5)

- **Read:** `get_pods`, `get_events`, `get_rollout`, `pod_logs` (per on-prem cluster; a
  read-only ClusterRole **without** `secrets`) · **Config:** `clusters` (name, API URL) ·
  **Secrets:** a kubeconfig or service account token per cluster

### `aws`: AWS read-only (planned, Phase 5)

- **Read:** `describe` (allowlisted `Describe*`/`List*`/`Get*` operations only) · **Config:**
  `aws_region`, allowed operations · **Secrets:** AWS keys of a read-only role

## Security

### `nexus_iq`: Sonatype Nexus IQ (planned, Phase 5)

CVE triage (PLAN.md §4): reads an application's latest policy violations and the remediation
versions, and sorts each CVE into developer fix / DevOps base image / no fix (contact security).

- **Read:** `application`, `report`, `remediation` · **Config:** `base_url`, the Nexus IQ
  application ID per service · **Secrets:** `user_token` (read-only)
