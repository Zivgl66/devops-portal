"""The map of every integration: built connector types plus the ones that are planned.

The admin page groups connectors by these categories and shows planned types as disabled cards,
so the whole picture is visible before anything is configured. docs/connectors.md describes the
same list (tests/test_connectors_catalog.py keeps them in step).

Status:
  built     a connector type you can configure (Helm values or Admin -> Connectors)
  settings  works today through PORTAL_* settings; becomes a connector type next
  planned   not built yet; `phase` says when (PLAN.md)
"""

from dataclasses import dataclass, field
from typing import Literal

from app.connectors.types import REGISTRY

Status = Literal["built", "settings", "planned"]

CATEGORIES: list[tuple[str, str]] = [
    ("ai", "AI"),
    ("ticketing", "Ticketing"),
    ("notifications", "Notifications"),
    ("source_control", "Source control"),
    ("ci_cd", "CI/CD"),
    ("observability", "Observability"),
    ("platform", "Platform"),
    ("security", "Security"),
]


@dataclass(frozen=True)
class Entry:
    type: str
    label: str
    category: str
    status: Status
    phase: int
    description: str
    read_tools: tuple[str, ...] = ()
    write_tools: tuple[str, ...] = ()  # gated by approvalMode (required by default)
    config: tuple[str, ...] = ()  # non-secret fields (planned types: the intended ones)
    secrets: tuple[str, ...] = ()
    notes: tuple[str, ...] = field(default=())


CATALOG: list[Entry] = [
    # --- AI -----------------------------------------------------------------------------------
    Entry(
        "llm",
        "LLM gateway",
        "ai",
        "built",
        4,
        "Claude through your LiteLLM proxy, or Bedrock / the Anthropic API directly. Used by "
        "the assistant (chat, summaries, ticket drafts).",
        config=(
            "provider",
            "base_url",
            "model",
            "chat_model",
            "fallback_model",
            "effort",
            "embedding_model",
            "aws_region",
        ),
        secrets=("api_key", "aws_access_key_id", "aws_secret_access_key", "aws_session_token"),
    ),
    Entry(
        "embeddings",
        "Embedding model",
        "ai",
        "built",
        4,
        "Turns memory (ticket fixes, runbooks, notes) into vectors in pgvector. Titan Text "
        "Embeddings V2 on Bedrock, directly or through LiteLLM.",
        config=("provider", "base_url", "model", "dimensions", "batch_size", "aws_region"),
        secrets=("api_key", "aws_access_key_id", "aws_secret_access_key", "aws_session_token"),
    ),
    # --- ticketing / notifications ------------------------------------------------------------
    Entry(
        "jira",
        "Jira Data Center",
        "ticketing",
        "settings",
        2,
        "Create a Jira issue from a ticket or link one, and sync its status. Works today "
        "through PORTAL_JIRA_* settings; moves to a connector next.",
        read_tools=("get_issue",),
        write_tools=("create_issue",),
        config=("base_url", "browse_url", "default_project", "default_issue_type"),
        secrets=("token",),
        notes=("Creating issues is a person's click on the ticket, not an agent action.",),
    ),
    Entry(
        "email",
        "Email (SMTP / SES)",
        "notifications",
        "settings",
        2,
        "Notification email through an SMTP server or Amazon SES. Works today through "
        "PORTAL_EMAIL_* / PORTAL_SMTP_* settings; moves to a connector next.",
        config=("backend", "from", "smtp_host", "smtp_port", "smtp_starttls", "aws_region"),
        secrets=("smtp_password", "aws_access_key_id", "aws_secret_access_key"),
    ),
    # --- source control -----------------------------------------------------------------------
    Entry(
        "bitbucket",
        "Bitbucket Data Center",
        "source_control",
        "built",
        5,
        "Your self-hosted Bitbucket Data Center (REST 1.0, HTTP access token). The agent reads "
        "files and commits in allowlisted repos and can propose a PR from its own portal-agent/ "
        "branch; a person approves it (or a rule set to auto). It never merges.",
        read_tools=("bitbucket_get_file", "bitbucket_list_commits"),
        write_tools=("bitbucket_open_pr",),
        config=("base_url", "verify_tls", "read_repos", "allow_writes", "write_repos", "max_files"),
        secrets=("token (HTTP access token)",),
    ),
    Entry(
        "azure_devops",
        "Azure DevOps / TFS",
        "source_control",
        "built",
        5,
        "On-prem Azure DevOps Server / TFS (or Services): a collection URL (e.g. "
        "https://tfs.example/tfs/DefaultCollection), a PAT and api_version (5.1 for Azure DevOps "
        "Server 2019, 2019 Update 1). Reads files and commits; proposes a PR from its own "
        "portal-agent/ branch for a person to approve. It never merges.",
        read_tools=("azure_devops_get_file", "azure_devops_list_commits"),
        write_tools=("azure_devops_open_pr",),
        config=(
            "collection_url",
            "verify_tls",
            "api_version",
            "read_repos",
            "allow_writes",
            "write_repos",
            "max_files",
        ),
        secrets=("pat",),
        notes=("PATs work on Azure DevOps Server 2019; NTLM/Kerberos is not needed.",),
    ),
    # --- CI/CD --------------------------------------------------------------------------------
    Entry(
        "jenkins",
        "Jenkins",
        "ci_cd",
        "built",
        5,
        "Build results, pipeline stages and console tails (with the Nexus IQ report links). "
        "Can propose a run of an allowlisted job with allowlisted parameter values; a person "
        "approves it (or a rule set to auto) and can cancel it.",
        read_tools=("jenkins_build", "jenkins_console_tail"),
        write_tools=("jenkins_trigger",),
        config=("base_url", "verify_tls", "read_jobs", "allow_writes", "trigger_jobs"),
        secrets=("user", "api_token"),
    ),
    Entry(
        "argocd",
        "Argo CD",
        "ci_cd",
        "built",
        5,
        "Application sync and health, the last sync result (with failed resources), unhealthy "
        "resources and recent revisions.",
        read_tools=("argocd_app_status",),
        config=("base_url", "verify_tls", "apps"),
        secrets=("token",),
    ),
    # --- observability ------------------------------------------------------------------------
    Entry(
        "prometheus",
        "Prometheus",
        "observability",
        "built",
        5,
        "PromQL instant/range queries (range, step and series capped) and firing alerts. Also "
        "Thanos, Mimir and VictoriaMetrics.",
        read_tools=("prometheus_query", "prometheus_query_range", "prometheus_alerts"),
        config=("base_url", "verify_tls", "username", "org_id", "max_range_hours"),
        secrets=("token",),
    ),
    Entry(
        "loki",
        "Loki",
        "observability",
        "built",
        5,
        "LogQL with line and time-window caps; a bare pipeline runs on the service's streams.",
        read_tools=("loki_query",),
        config=("base_url", "verify_tls", "username", "tenant", "max_minutes"),
        secrets=("token",),
    ),
    Entry(
        "elasticsearch",
        "Elasticsearch / OpenSearch",
        "observability",
        "built",
        5,
        "Log search (Lucene query string) over an index allowlist, newest first, size-capped.",
        read_tools=("es_search",),
        config=(
            "base_url",
            "verify_tls",
            "username",
            "indices",
            "timestamp_field",
            "message_field",
        ),
        secrets=("api_key", "password"),
    ),
    Entry(
        "cloudwatch",
        "CloudWatch",
        "observability",
        "built",
        5,
        "Logs Insights over allowlisted log groups and metric statistics, with a read-only "
        "role (IRSA / instance role, an assumed role, or an access key).",
        read_tools=("cloudwatch_logs_insights", "cloudwatch_metric"),
        config=(
            "region",
            "role_arn",
            "endpoint_url",
            "log_groups",
            "metric_namespaces",
            "max_minutes",
            "query_wait_seconds",
        ),
        secrets=("access_key_id", "secret_access_key", "session_token"),
    ),
    # --- platform -----------------------------------------------------------------------------
    Entry(
        "kubernetes",
        "Kubernetes",
        "platform",
        "built",
        5,
        "Pods, events, rollouts and container logs of one on-prem cluster (one connector per "
        "cluster), with a read-only ClusterRole that can't read Secrets.",
        read_tools=("k8s_list_pods", "k8s_pod_events", "k8s_deployment_status", "k8s_pod_logs"),
        config=("api_url", "in_cluster", "verify_tls", "ca_cert", "namespaces", "log_tail_lines"),
        secrets=("token",),
    ),
    Entry(
        "aws",
        "AWS (read-only)",
        "platform",
        "built",
        5,
        "Allowlisted Describe*/List*/Get* calls only; secrets, keys and parameters are never "
        "readable, whatever the allowlist says.",
        read_tools=("aws_describe",),
        config=("region", "role_arn", "endpoint_url", "operations"),
        secrets=("access_key_id", "secret_access_key", "session_token"),
    ),
    # --- security -----------------------------------------------------------------------------
    Entry(
        "nexus_iq",
        "Sonatype Nexus IQ",
        "security",
        "built",
        5,
        "CVE triage: an application's latest policy violations and remediation versions, "
        "sorted into developer fix / DevOps base image / contact security.",
        read_tools=("nexus_iq_report",),
        config=("base_url", "verify_tls", "applications", "min_threat"),
        secrets=("user", "password"),
    ),
]


def catalog() -> list[dict]:
    """Categories with their entries, for the admin page."""
    by_cat: dict[str, list[Entry]] = {key: [] for key, _ in CATEGORIES}
    for entry in CATALOG:
        by_cat[entry.category].append(entry)
    return [
        {
            "key": key,
            "label": label,
            "items": [
                {
                    "type": e.type,
                    "label": e.label,
                    "status": e.status,
                    "phase": e.phase,
                    "description": e.description,
                    "read_tools": list(e.read_tools),
                    "write_tools": list(e.write_tools),
                    "config": list(e.config),
                    "secrets": list(e.secrets),
                    "notes": list(e.notes),
                    "configurable": e.status == "built" and e.type in REGISTRY,
                }
                for e in by_cat[key]
            ],
        }
        for key, label in CATEGORIES
    ]
