from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All settings come from PORTAL_* environment variables (or a .env file)."""

    model_config = SettingsConfigDict(
        env_prefix="PORTAL_",
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: Literal["development", "test", "production"] = "development"
    database_url: str = "postgresql+asyncpg://portal:REDACTED@localhost:5433/devops_portal"
    cors_origins: list[str] = []

    # --- auth ---
    auth_mode: Literal["entra", "dev"] = "dev"
    dev_auth_secret: SecretStr = SecretStr("REDACTED")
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

    @property
    def api_scope(self) -> str:
        return self.entra_api_scope or f"api://{self.entra_client_id}/access_as_user"

    @model_validator(mode="after")
    def _check_auth(self) -> "Settings":
        if self.auth_mode == "dev" and self.env == "production":
            raise ValueError("PORTAL_AUTH_MODE=dev is not allowed when PORTAL_ENV=production")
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
