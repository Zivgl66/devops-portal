import logging
import os
import secrets
from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url


class Settings(BaseSettings):
    """All settings come from PORTAL_* environment variables (or a .env file)."""

    model_config = SettingsConfigDict(
        env_prefix="PORTAL_",
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        # A folder of files named like the env vars (portal_dev_auth_secret, ...): local stacks
        # generate their secrets there (scripts/dev_secrets.py) instead of hard-coding them.
        secrets_dir=os.environ.get("PORTAL_SETTINGS_DIR") or None,
    )

    env: Literal["development", "test", "production"] = "development"
    database_url: str = "postgresql+asyncpg://portal@localhost:5433/devops_portal"
    # An external database (AWS RDS) by parts; when database_host is set these win over the URL.
    database_host: str = ""
    database_port: int = 5432
    database_name: str = "devops_portal"
    database_user: str = ""
    database_password: SecretStr = SecretStr("")
    # disable | require | verify-ca | verify-full (RDS: verify-full with the RDS CA bundle)
    database_sslmode: Literal["disable", "require", "verify-ca", "verify-full"] = "disable"
    database_ssl_root_cert: str = ""  # path to a CA bundle, e.g. /etc/portal/db-ca/ca.pem
    database_pool_size: int = 5
    database_max_overflow: int = 10
    database_statement_timeout_ms: int = 0  # 0 = the server's default
    # Endpoint for session-bound connections (LISTEN/NOTIFY, advisory locks): the RDS instance or
    # cluster endpoint when the pooled host is an RDS Proxy. Empty = the same host.
    database_direct_host: str = ""
    cors_origins: list[str] = []

    # --- auth ---
    auth_mode: Literal["entra", "dev"] = "dev"
    # Signs dev sign-in tokens. Empty = a random one per process (sign-ins end on restart).
    dev_auth_secret: SecretStr = SecretStr("")
    entra_tenant_id: str = ""
    entra_client_id: str = ""
    entra_api_scope: str = ""
    role_admin: str = "Admin"
    role_contributor: str = "Contributor"
    # Client secret of the same app registration, for reading users' department from Microsoft
    # Graph (application permission User.Read.All). Empty = teams come only from admins.
    graph_client_secret: SecretStr = SecretStr("")

    # --- tickets ---
    ticket_prefix: str = "OPS"
    # Where people open the portal; used for links in emails and Jira issues.
    public_url: str = "http://localhost:3030"
    # Resolved tickets close themselves after this many days (0 = never).
    auto_close_days: int = 7

    # --- notifications ---
    # log  = write emails to the worker log (default; nothing is sent)
    # smtp = an SMTP server (local dev: Mailpit)
    # ses  = Amazon SES (credentials from the usual AWS chain)
    email_backend: Literal["log", "smtp", "ses"] = "log"
    email_from: str = "DevOps Portal <devops-portal@example.com>"
    # One shared inbox for "new ticket" mail (e.g. the DevOps team list). Empty = email each
    # Contributor/Admin who hasn't turned new-ticket emails off.
    notify_team_email: str = ""
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_starttls: bool = False
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    worker_interval_seconds: int = 15
    # where the background jobs (email, SLA, auto-close, Jira sync, knowledge base) run:
    # inprocess = a loop inside each api process (they lock in Postgres, so replicas are safe);
    # separate = only in `python -m app.worker` (its own Deployment); off = nowhere (tests)
    background_jobs: Literal["inprocess", "separate", "off"] = "inprocess"
    # the api and the agent container only talk through Postgres: how long an approval or a
    # "Test connection" waits for the agent to finish before answering "still running"
    agent_action_wait_seconds: float = 20
    connector_test_wait_seconds: float = 25
    # diagnosis agent (PLAN.md §4): runs at once per agent process, and how often it polls
    agent_concurrency: int = 2
    agent_poll_seconds: float = 2
    agent_max_tool_calls: int = 15
    agent_max_seconds: int = 300
    # changes the agent proposes (PRs, Jenkins triggers): caps on top of each connector's
    # allowlist and approval mode
    agent_max_actions_per_run: int = 3
    agent_max_actions_per_hour: int = 20
    agent_action_ttl_hours: int = 24  # unapproved proposals expire

    # --- Jira Data Center (self-hosted) ---
    jira_base_url: str = ""  # REST API base, e.g. https://jira.example.internal
    jira_browse_url: str = ""  # what people's browsers use for links; defaults to jira_base_url
    jira_token: SecretStr = SecretStr("")  # a personal access token of a service account
    jira_default_project: str = ""
    jira_default_issue_type: str = "Task"
    jira_sync_minutes: int = 5

    @property
    def jira_enabled(self) -> bool:
        return bool(self.jira_base_url and self.jira_token.get_secret_value())

    # --- attachments ---
    storage_backend: Literal["local", "s3"] = "local"
    storage_local_path: str = "./data/attachments"
    s3_bucket: str = ""
    s3_prefix: str = "attachments/"
    s3_endpoint_url: str = ""  # set for MinIO / other S3-compatible stores
    max_attachment_mb: int = 25

    # --- llm ---
    llm_provider: Literal["litellm", "anthropic", "bedrock"] = "litellm"
    llm_base_url: str = ""
    llm_api_key: SecretStr = SecretStr("")
    llm_model: str = "claude-opus-5-5"
    # The chat widget can use a cheaper alias (PLAN.md open question 8); empty = llm_model.
    llm_chat_model: str = ""
    # Tried once when the main model declines a request (stop_reason "refusal"); empty = none.
    llm_fallback_model: str = "claude-opus-4-8"
    # output_config.effort for the assistant's calls; empty = the model's default.
    llm_effort: str = "low"
    llm_embedding_model: str = ""
    aws_region: str = "us-east-1"
    # AWS keys for Bedrock (the llm/embeddings connectors carry their own; these are the env
    # fallback). Empty = the usual AWS chain. On-prem there is no IRSA: use a Secret, or IAM
    # Roles Anywhere through a credential_process profile.
    aws_access_key_id: SecretStr = SecretStr("")
    aws_secret_access_key: SecretStr = SecretStr("")
    aws_session_token: SecretStr = SecretStr("")

    # --- connectors (see app/connectors/store.py) ---
    # A connector YAML file or a directory of them (Helm mounts its ConfigMap here).
    connectors_path: str = ""
    # Kubernetes Secrets named in a connector's secretRef are mounted here as <name>/<key>.
    connectors_secrets_dir: str = "/etc/portal/secrets"
    # Fernet key that encrypts secrets of connectors made in the admin UI.
    connectors_encryption_key: SecretStr = SecretStr("")

    # --- AI assistant ---
    assistant_enabled: bool = True
    # Requests (chat messages + pre-submit lookups) per person per hour.
    assistant_rate_limit_per_hour: int = 60
    # Minimum cosine similarity for a knowledge-base entry to count as "this looks like it".
    assistant_min_similarity: float = 0.4
    assistant_max_suggestions: int = 3

    @property
    def llm_configured(self) -> bool:
        if not self.assistant_enabled:
            return False
        return self.llm_provider != "litellm" or bool(self.llm_base_url)

    @property
    def embeddings_configured(self) -> bool:
        return (
            self.llm_configured
            and self.llm_provider == "litellm"
            and bool(self.llm_embedding_model)
        )

    def sqlalchemy_url(self, *, direct: bool = False) -> str:
        """The async SQLAlchemy URL; `direct` swaps in database_direct_host if there is one."""
        if self.database_host:
            url = URL.create(
                "postgresql+asyncpg",
                username=self.database_user or None,
                password=self.database_password.get_secret_value() or None,
                host=self.database_host,
                port=self.database_port,
                database=self.database_name,
            )
        else:
            url = make_url(self.database_url)
        if direct and self.database_direct_host:
            url = url.set(host=self.database_direct_host)
        return url.render_as_string(hide_password=False)

    @property
    def api_scope(self) -> str:
        return self.entra_api_scope or f"api://{self.entra_client_id}/access_as_user"

    @model_validator(mode="after")
    def _check_auth(self) -> "Settings":
        if self.auth_mode == "dev" and self.env == "production":
            raise ValueError("PORTAL_AUTH_MODE=dev is not allowed when PORTAL_ENV=production")
        if self.auth_mode == "dev" and not self.dev_auth_secret.get_secret_value():
            logging.getLogger(__name__).warning(
                "PORTAL_DEV_AUTH_SECRET is not set: using a random one for this process"
            )
            self.dev_auth_secret = SecretStr(secrets.token_urlsafe(32))
        if self.auth_mode == "dev" and len(self.dev_auth_secret.get_secret_value()) < 32:
            raise ValueError("PORTAL_DEV_AUTH_SECRET must be at least 32 characters")
        if self.auth_mode == "entra" and not (self.entra_tenant_id and self.entra_client_id):
            raise ValueError(
                "PORTAL_AUTH_MODE=entra needs PORTAL_ENTRA_TENANT_ID and PORTAL_ENTRA_CLIENT_ID"
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
