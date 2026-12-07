"""Adapters to external systems: each module declares its connector type (config, secrets,
test) and the agent tools that use it. Importing this package registers the types in
app.connectors.types.REGISTRY (which imports it in turn, so either import order works)."""

import app.connectors.types as _types  # noqa: I001 - must come first (see above)
from app.agent.adapters import (
    argocd,
    aws,
    azure_devops,
    bitbucket,
    cloudwatch,
    elasticsearch,
    jenkins,
    loki,
    nexus_iq,
    prometheus,
)

MODULES = [
    argocd,
    jenkins,
    prometheus,
    loki,
    elasticsearch,
    cloudwatch,
    aws,
    nexus_iq,
    bitbucket,
    azure_devops,
]

ADAPTER_TYPES = {m.TYPE.name: m.TYPE for m in MODULES}
ADAPTER_TOOLS = [t for m in MODULES for t in m.TOOLS]
_types.REGISTRY.update(ADAPTER_TYPES)
