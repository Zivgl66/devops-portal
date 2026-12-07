"""Where a service lives, per connector type: the agent's starting point (PLAN.md §4).

Stored on services.infra as JSON. Only the sections for built connector types are accepted, so a
typo is caught when an admin saves the service instead of silently ignored at run time. Every
section names its connector (empty = the connector named like the type, else the first one).
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

DNS_LABEL = r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$"
CONNECTOR = Field("", max_length=63, description="Connector name; empty = the default one")


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connector: str = CONNECTOR


class KubernetesInfra(_Section):
    namespace: str = Field(pattern=DNS_LABEL)
    deployment: str = Field("", max_length=253)
    label_selector: str = Field("", max_length=300, description="e.g. app=checkout-api")


class ArgoCdInfra(_Section):
    app: str = Field(min_length=1, max_length=253, description="Argo CD application name")


class JenkinsInfra(_Section):
    job: str = Field(min_length=1, max_length=400, description="Job path, e.g. team/checkout/main")


class PrometheusInfra(_Section):
    selector: str = Field(
        "", max_length=300, description='Label matchers, e.g. namespace="shop",app="checkout-api"'
    )


class LokiInfra(_Section):
    selector: str = Field(
        min_length=2, max_length=300, description='Stream selector, e.g. {namespace="shop"}'
    )


class ElasticsearchInfra(_Section):
    index: str = Field(min_length=1, max_length=200, description="Index or pattern, e.g. logs-*")
    filter: str = Field(
        "", max_length=300, description='Query that narrows to the service: service.name:"x"'
    )


class CloudWatchInfra(_Section):
    log_groups: list[str] = Field(default_factory=list, max_length=10)


class AwsInfra(_Section):
    hints: str = Field(
        "", max_length=500, description="Where it runs, e.g. ECS cluster prod / service checkout"
    )


class NexusIqInfra(_Section):
    application: str = Field(min_length=1, max_length=200, description="Application public id")


class RepoInfra(_Section):
    project: str = Field(min_length=1, max_length=200)
    repo: str = Field(min_length=1, max_length=200)
    branch: str = Field("", max_length=200, description="Default branch; empty = the repo's")


class ServiceInfra(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kubernetes: KubernetesInfra | None = None
    argocd: ArgoCdInfra | None = None
    jenkins: JenkinsInfra | None = None
    prometheus: PrometheusInfra | None = None
    loki: LokiInfra | None = None
    elasticsearch: ElasticsearchInfra | None = None
    cloudwatch: CloudWatchInfra | None = None
    aws: AwsInfra | None = None
    nexus_iq: NexusIqInfra | None = None
    bitbucket: RepoInfra | None = None
    azure_devops: RepoInfra | None = None

    def describe(self) -> list[str]:
        """One line per mapped system, for the agent's first message."""
        lines = []
        for kind, section in self:
            if section is None:
                continue
            values = section.model_dump(exclude_defaults=True)
            parts = " ".join(
                f"{k}={','.join(v) if isinstance(v, list) else v}"
                for k, v in values.items()
                if v not in ("", [])
            )
            lines.append(f"{kind}: {parts}")
        return lines


class InfraError(ValueError):
    pass


def validate_infra(data: dict[str, Any] | None) -> dict[str, Any]:
    try:
        return ServiceInfra.model_validate(data or {}).model_dump(exclude_none=True)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()
        )
        raise InfraError(problems) from exc


def parse_infra(data: dict[str, Any] | None) -> ServiceInfra:
    """Lenient read of stored data (an old or hand-edited row must not break a run)."""
    try:
        return ServiceInfra.model_validate(data or {})
    except ValidationError:
        return ServiceInfra()
