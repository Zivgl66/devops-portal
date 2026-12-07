"""Where a service lives, per connector type: the agent's starting point (PLAN.md §4).

Stored on services.infra as JSON. Only the sections for built connector types are accepted, so a
typo is caught when an admin saves the service instead of silently ignored at run time.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

DNS_LABEL = r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$"


class KubernetesInfra(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connector: str = Field("", description="Kubernetes connector name; empty = the default one")
    namespace: str = Field(pattern=DNS_LABEL)
    deployment: str = Field("", max_length=253)
    label_selector: str = Field("", max_length=300, description="e.g. app=checkout-api")


class ServiceInfra(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kubernetes: KubernetesInfra | None = None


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
