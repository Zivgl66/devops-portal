# Connectors

Every integration the portal talks to is a **connector**: a typed, configurable object instead of
hard-coded settings. This page lists all of them, built and planned. The same list drives
**Admin → Connectors**, where planned types show as disabled "Planned (Phase N)" cards.

**Where each connector runs.** `llm` and `embeddings` run in the **api** pod (the agent pod
gets them too: it calls the LLM). Every other
built type (kubernetes, argocd, jenkins, prometheus, loki, elasticsearch, cloudwatch, aws,
nexus_iq, bitbucket, azure_devops) runs in the **agent** pod: its tools, its approved changes and
its "Test connection" (the api queues the test and shows the agent's answer). The chart mounts a
connector's `secretRef` Secret only into the pod it runs in, so the api never holds the agent's
credentials. Secrets saved in the UI are encrypted by the api and decrypted where they're used.

**Where connectors are defined** (see PLAN.md §2 "Connectors"):

- **Git**: `connectors:` in the Helm values, rendered into a ConfigMap. Read-only in the UI
  ("Managed in Git"). Secrets come from a Kubernetes Secret named in `secretRef`.
- **Admin UI**: Admin → Connectors. Secrets are encrypted with `PORTAL_CONNECTORS_ENCRYPTION_KEY`
  and never shown again.
- A name defined in Git wins over a UI connector with the same name.

**Status**: **built** = configurable now · **settings** = works today through `PORTAL_*`
settings and becomes a connector next · **planned** = not built yet (the phase is in PLAN.md).

**Write tools** change something outside the portal. They are off unless the connector sets
`allow_writes: true`, only touch allowlisted repos/jobs, and follow `approval_mode`:

- `required` (default): the agent's call only **records a proposal**, shown on the ticket's
  Diagnosis card to the team ( summary, branch, file contents or job parameters). Nothing is created,
  pushed or triggered until a Contributor clicks **Approve**; **Reject** drops it. Proposals
  expire after `PORTAL_AGENT_ACTION_TTL_HOURS` (24).
- `auto`: it runs at once and shows on the card the same way, with **Undo**.

Set it per connector, and override it per repo/job rule (`write_repos[].approval_mode`,
`trigger_jobs[].approval_mode`); the most specific wins. In both modes: PRs come only from the
agent's own `portal-agent/` branch, it never merges, at most `PORTAL_AGENT_MAX_ACTIONS_PER_RUN`
(3) proposals per run and `PORTAL_AGENT_MAX_ACTIONS_PER_HOUR` (20) overall, the kill switch blocks
approvals too, the connector is re-read at approval time (turning `allow_writes` off stops
pending proposals), and every proposal, decision and undo is on the ticket's timeline with who
made it.

| Category | Type | Status | Read tools | Write tools |
|---|---|---|---|---|
| AI | `llm` | built (Phase 4) | – | – |
| AI | `embeddings` | built (Phase 4) | – | – |
| Ticketing | `jira` | settings (Phase 2) | get_issue | create_issue (a person's click) |
| Notifications | `email` | settings (Phase 2) | – | – |
| Source control | `bitbucket` | **built** | bitbucket_get_file, bitbucket_list_commits | bitbucket_open_pr |
| Source control | `azure_devops` | **built** | azure_devops_get_file, azure_devops_list_commits | azure_devops_open_pr |
| CI/CD | `jenkins` | **built** | jenkins_build, jenkins_console_tail | jenkins_trigger |
| CI/CD | `argocd` | **built** | argocd_app_status | – |
| Observability | `prometheus` | **built** | prometheus_query, prometheus_query_range, prometheus_alerts | – |
| Observability | `loki` | **built** | loki_query | – |
| Observability | `elasticsearch` | **built** | es_search | – |
| Observability | `cloudwatch` | **built** | cloudwatch_logs_insights, cloudwatch_metric | – |
| Platform | `kubernetes` | **built** | k8s_list_pods, k8s_pod_events, k8s_deployment_status, k8s_pod_logs | – |
| Platform | `aws` | **built** | aws_describe | – |
| Security | `nexus_iq` | **built** | nexus_iq_report | – |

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

### `bitbucket`: Bitbucket Data Center (built)

Your self-hosted **Bitbucket Data Center** (REST API 1.0, HTTP access tokens). Cloud later.

| Tool | What it does |
| --- | --- |
| `bitbucket_get_file` | reads a file (default branch or a ref) in an allowlisted repo |
| `bitbucket_list_commits` | recent commits, optionally for one path |
| `bitbucket_open_pr` | **write**: proposes a PR: a new branch `portal-agent/<ticket>-<hex>` from the default branch, whole-file changes (at most `max_files`, 200 kB each, no `..`/`.git` paths), and a PR into the default branch whose description ends with the ticket key and "opened by the portal's diagnosis agent" |

| Config | Meaning |
| --- | --- |
| `base_url`, `verify_tls` | the server |
| `read_repos` | `PROJECT/repo` globs it may read (default `*`) |
| `allow_writes` | off by default: no write tool is offered to the agent at all |
| `approval_mode` | `required` (default) or `auto`, for the whole connector |
| `write_repos` | where it may open PRs: `[{match: "SHOP/*", approval_mode: auto}]`; the first match wins and its `approval_mode` (if set) overrides the connector's. Empty = nowhere |
| `max_files` | files per PR (default 10) |

**Secrets:** `token`: an HTTP access token (project or repo scoped) with repository write.
Keep the default branch protected in Bitbucket: the agent never pushes to it, and never merges.
**Undo** declines the PR and deletes the agent's branch (refused once someone merged it).

**Map a service** in Where it runs › Bitbucket: `project` and `repo`.

### `azure_devops`: Azure DevOps / TFS (built)

On-prem Azure DevOps Server / TFS and Azure DevOps Services. Yours is **Azure DevOps Server 2019
Update 1** (build `2019 Update 1`): REST API **5.1** with personal access tokens.

| Tool | What it does |
| --- | --- |
| `azure_devops_get_file` | reads a file (default branch or a ref) |
| `azure_devops_list_commits` | recent commits, optionally for one path |
| `azure_devops_open_pr` | **write**: proposes a PR, same rules as Bitbucket: one push that creates `portal-agent/<ticket>-<hex>` from the default branch's head with the file changes, then a PR into the default branch |

| Config | Meaning |
| --- | --- |
| `collection_url` | e.g. `https://tfs.example/tfs/DefaultCollection` or `https://dev.azure.com/<org>` |
| `api_version` | `5.1` (default, Server 2019); newer servers and Services can use 7.x |
| `verify_tls`, `read_repos`, `allow_writes`, `approval_mode`, `write_repos`, `max_files` | as for Bitbucket, with `project/repo` globs |

**Secrets:** `pat` with Code (read & write). PATs work on Server 2019; NTLM/Kerberos is not
needed. **Undo** abandons the PR and deletes the agent's branch.

**Map a service** in Where it runs › Azure DevOps: `project` and `repo`.

## CI/CD

### `jenkins`: Jenkins (built)

| Tool | What it reads |
| --- | --- |
| `jenkins_build` | a build (default `lastBuild`): result, start, duration, causes, parameters, the Git revision and changes, pipeline stages (stage view plugin), and the job's recent results |
| `jenkins_console_tail` | the end of the console log (10-300 lines), its first error lines, and any Nexus IQ report links it printed |
| `jenkins_trigger` | **write**: proposes a run of an allowlisted job with allowed parameter values; on approval it gets a CSRF crumb and calls `buildWithParameters` (or `build`), then links the queue item. **Undo** cancels the queued item or stops the running build |

| Config | Meaning |
| --- | --- |
| `base_url` | Jenkins URL, e.g. `https://jenkins.example` |
| `verify_tls` | check the server certificate (default on) |
| `read_jobs` | glob allowlist over job paths the agent may read (default `*`), e.g. `shop/*` |
| `allow_writes`, `approval_mode` | as for Bitbucket |
| `trigger_jobs` | jobs it may run and the values each parameter may take: `[{job: "shop/*/deploy", parameters: {ENV: [staging]}, approval_mode: auto}]`; `["*"]` allows any value, unlisted parameters are refused |

**Secrets:** `user` and `api_token` (Basic auth). Give that user Overall/Read and Job/Read
only, plus Job/Build (and Job/Cancel for undo) on the jobs in `trigger_jobs` if writes are on.

**Map a service** in Where it runs › Jenkins: `job` is the job path with folders,
e.g. `shop/checkout-api/main` (→ `/job/shop/job/checkout-api/job/main`).

### `argocd`: Argo CD (built)

`argocd_app_status` reads one Application: sync status and revision, health (and its message),
conditions, the last sync operation (phase, message, failed resources), resources that aren't
Healthy, and the last three deployed revisions. That is usually enough to tie a breakage to a
deploy ("Degraded since the 09:58 sync of a1b2c3d").

| Config | Meaning |
| --- | --- |
| `base_url` | Argo CD server URL, e.g. `https://argocd.example` |
| `verify_tls` | check the server certificate (default on) |
| `apps` | glob allowlist of application names the agent may read (default `*`) |

**Secret:** `token`, an API token of a read-only local account. In `argocd-cm` add
`accounts.portal: apiKey`, in `argocd-rbac-cm` give it `p, portal, applications, get, */*, allow`,
then `argocd account generate-token --account portal`.

**Map a service** in Admin › Services › Where it runs › Argo CD: `app` is the Application name.

## Observability

### `prometheus`: Prometheus and compatibles (built)

| Tool | What it reads |
| --- | --- |
| `prometheus_query` | a PromQL instant query; up to 30 series |
| `prometheus_query_range` | a range query over the last N minutes (capped by `max_range_hours`); the step grows so a series has at most 240 points, and each comes back summarized (min, max, first, last, ~12 samples) |
| `prometheus_alerts` | firing and pending alerts, the service's own first |

In a query, `{{selector}}` becomes the service's label matchers, e.g.
`rate(http_requests_total{{{selector}},code=~"5.."}[5m])`.

| Config | Meaning |
| --- | --- |
| `base_url` | e.g. `https://prometheus.example` (Thanos Query, Mimir `/prometheus`, VictoriaMetrics work too) |
| `verify_tls` | check the server certificate (default on) |
| `username` | set for Basic auth (Grafana Cloud, a proxy); empty = `token` is a Bearer token |
| `org_id` | `X-Scope-OrgID` for a Mimir/Cortex tenant |
| `max_range_hours` | longest range query (1-168, default 24) |

**Secret:** `token` (optional when Prometheus has no auth).
**Map a service:** `selector` = label matchers, e.g. `namespace="shop",app="checkout-api"`.

### `loki`: Grafana Loki (built)

`loki_query` runs LogQL over the last N minutes (up to `max_minutes`, default 360) and returns
up to 200 lines, newest first, each tagged with its namespace/app/pod. A query that starts with a
pipeline (`|= "ERROR"`, `|~ "timeout|refused"`) runs on the service's own streams; metric queries
(`count_over_time`, `rate`) come back as series.

| Config | Meaning |
| --- | --- |
| `base_url` | e.g. `https://loki.example` |
| `verify_tls` | check the server certificate (default on) |
| `username` | set for Basic auth; empty = `token` is a Bearer token |
| `tenant` | `X-Scope-OrgID` for multi-tenant Loki |
| `max_minutes` | widest window a query may cover (5-1440, default 360) |

**Secret:** `token` (optional). **Map a service:** `selector` = the stream selector, e.g.
`{namespace="shop",app="checkout-api"}`.

### `elasticsearch`: Elasticsearch / OpenSearch (built)

`es_search` runs a Lucene query string (`level:ERROR AND message:"timeout"`) over the last N
minutes (up to 1440) and returns up to 50 hits, newest first: time, index, level, service, pod
and the message (500 chars). Without an `index` it searches the service's index and adds its
`filter`.

| Config | Meaning |
| --- | --- |
| `base_url` | e.g. `https://es.example:9200` (OpenSearch works the same) |
| `verify_tls` | check the server certificate (default on) |
| `username` | set to use Basic auth with the `password` secret; empty = the `api_key` secret |
| `indices` | glob allowlist of index patterns (default `logs-*`); hidden `.indices` need an explicit entry |
| `timestamp_field`, `message_field` | default `@timestamp` and `message` |

**Secrets:** `api_key` (the base64 `id:api_key` Elasticsearch gives you), or `password`. Create the
key with `read` and `view_index_metadata` on the allowlisted indices only.
**Map a service:** `index` (e.g. `logs-shop-*`) and an optional `filter` (`service.name:"checkout-api"`).

### `cloudwatch`: Amazon CloudWatch (built)

| Tool | What it reads |
| --- | --- |
| `cloudwatch_logs_insights` | a Logs Insights query over up to 10 allowlisted log groups (the service's by default), last N minutes, up to 100 rows; waits up to `query_wait_seconds`, then stops the query and returns what it has |
| `cloudwatch_metric` | statistics of one metric (namespace allowlist), summarized as min/max/last + ~12 samples |

| Config | Meaning |
| --- | --- |
| `region` | e.g. `eu-west-1` |
| `role_arn` | a read-only role to assume; empty = use the credentials as they are |
| `endpoint_url` | a VPC endpoint or LocalStack; empty = the public endpoint |
| `log_groups` | glob allowlist of log groups (default `*`) |
| `metric_namespaces` | glob allowlist of metric namespaces (default `AWS/*`) |
| `max_minutes`, `query_wait_seconds` | widest window (default 1 day) and how long to wait for a query (default 25 s) |

**Credentials:** on EKS give the portal's ServiceAccount an IAM role (IRSA) and leave the secrets
empty; otherwise `access_key_id` / `secret_access_key` (/ `session_token`). The role needs
`logs:DescribeLogGroups`, `logs:StartQuery`, `logs:GetQueryResults`, `logs:StopQuery` on the
allowed groups and `cloudwatch:GetMetricStatistics`.
**Map a service:** `log_groups`, e.g. `/ecs/shop/checkout-api`.

## Platform

### `kubernetes`: one cluster, read-only (built)

One connector per cluster; its **name** is what a service's mapping refers to (empty = the
connector named `kubernetes`, else the first one). The diagnosis agent gets these tools:

| Tool | What it reads |
|---|---|
| `k8s_list_pods` | pods in a namespace (optionally a label selector): phase, restarts, state, last exit reason |
| `k8s_pod_events` | recent events for one pod (scheduling, image pulls, OOM, probes, back-off) |
| `k8s_deployment_status` | replicas ready/updated/available, images, revision, conditions |
| `k8s_pod_logs` | the tail of a container log; `previous: true` for the run that crashed |

Only GET requests exist in the adapter. Every result is redacted (tokens, passwords in URLs and
`key=value`, private keys, JWTs, AWS key IDs) and capped at 6,000 characters before the model or
the run log sees it. The agent may read only the namespaces in `namespaces` plus the namespace
each service is mapped to; anything else is refused before a request is made.

| Config | Meaning |
|---|---|
| `api_url` | API server URL, e.g. `https://k8s-prod.example:6443` |
| `in_cluster` | use the portal pod's own ServiceAccount (the cluster the portal runs in) |
| `verify_tls`, `ca_cert` | TLS checks; paste the cluster CA PEM if it isn't publicly trusted |
| `namespaces` | extra namespaces the agent may read |
| `log_tail_lines` | lines per log read (10-2000, default 200) |

**Secret:** `token`, a ServiceAccount token (not a kubeconfig). Give it a read-only role without
`secrets` and `configmaps`, e.g. per namespace:

```yaml
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata: { name: devops-portal-agent-read, namespace: checkout }
rules:
  - apiGroups: [""]
    resources: [pods, pods/log, events, services, endpoints]
    verbs: [get, list, watch]
  - apiGroups: [apps]
    resources: [deployments, replicasets, statefulsets, daemonsets]
    verbs: [get, list, watch]
```

then `kubectl create token devops-portal-agent --duration=8760h` (or a long-lived token Secret)
and put the token in the Secret named by `secretRef`.

**The cluster the portal runs in** needs no token: set `in_cluster: true` and, in the chart,
`agent.kubernetes.enabled: true` (and `agent.kubernetes.namespaces` to limit it to Roles in
those namespaces). The chart then creates the same read-only rules for the agent's own
ServiceAccount and mounts its token in the agent pod only (the api's ServiceAccount has no
cluster permissions and no token).

```yaml
connectors:
  - name: kubernetes
    type: kubernetes
    config: { in_cluster: true, namespaces: [checkout] }
agent:
  kubernetes: { enabled: true, namespaces: [checkout] }
```

Then map each service in **Admin → Services → Where it runs**: cluster, namespace, deployment,
pod label selector. Locally, compose talks to `api/scripts/fake_k8s.py` and kind reads itself,
with a crash-looping `checkout-api` in namespace `shop` (`task demo`).

### `aws`: AWS read-only (built)

`aws_describe` makes one allowlisted call such as `ecs:DescribeServices` with the API's own
parameters (`{"cluster": "prod", "services": ["checkout"]}`) and returns the response (12,000
chars at most). Only `Describe`/`List`/`Get`-style operations can be allowlisted, and some can
never be called whatever the list says: the `secretsmanager`, `kms`, `sts`, `iam` and SSO
services, and any operation whose name mentions secrets, passwords, credentials, tokens, keys,
parameters or objects (so no `ssm:GetParameter`, no `s3:GetObject`).

| Config | Meaning |
| --- | --- |
| `region`, `role_arn`, `endpoint_url` | as for `cloudwatch` |
| `operations` | `service:Operation` globs; the default covers ECS, EC2, ELBv2, RDS, Auto Scaling, EKS, Lambda configuration and CloudWatch alarms |

**Credentials:** as for `cloudwatch`. Attach AWS's `ReadOnlyAccess` (or `ViewOnlyAccess`) to the
role: the allowlist narrows what the agent asks for, IAM is what enforces it. The connection test
calls `sts:GetCallerIdentity`.
**Map a service:** `hints`, free text the agent reads (e.g. `ECS cluster prod, service checkout`).

## Security

### `nexus_iq`: Sonatype Nexus IQ (built)

CVE triage (PLAN.md §4). `nexus_iq_report` reads an application's latest policy report (release,
then stage-release, then build; or a given stage, or the report a Jenkins console linked to),
keeps the components whose non-waived violations reach `min_threat`, asks Nexus IQ for the
version that fixes each (up to 10 lookups), and says who should act:

| Owner | When | What to do |
| --- | --- | --- |
| `developer` | an application dependency (maven, npm, pypi, nuget, go...) with a fixed version | upgrade it, or for a transitive one upgrade the parent / pin it |
| `devops` | an OS package in the image (deb, rpm, apk) | move to a patched base image |
| `security` | no fixed version exists | a risk decision: waiver or compensating control |

| Config | Meaning |
| --- | --- |
| `base_url` | e.g. `https://iq.example` |
| `verify_tls` | check the server certificate (default on) |
| `applications` | glob allowlist of application public ids (default `*`) |
| `min_threat` | lowest policy threat level to report (1-10, default 7) |

**Secrets:** `user` and `password`: a user token (code and passcode) of an account that can view
the applications' reports.
**Map a service:** `application` = the Nexus IQ application public id.
