"""Sonatype Nexus IQ, read-only: an application's latest policy report, its vulnerable components,
the version that fixes each one, and who should act on it (CVE triage)."""

import re
from fnmatch import fnmatch
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.agent.core import (
    BUILDERS,
    HttpSource,
    SourceError,
    Tool,
    ToolContext,
    ToolError,
    as_text,
    clamp,
    connector_arg,
    schema,
)
from app.connectors.types import CheckResult, ConnectorType

STAGES = ("release", "stage-release", "build", "operate", "develop", "source")
VULN_ID = re.compile(r"\b(CVE-\d{4}-\d{4,}|sonatype-\d{4}-\d+)\b", re.I)
REPORT_LINK = re.compile(r"/ui/links/application/([^/\s]+)/report/([\w-]+)")
APP_DEPENDENCY = ("maven", "npm", "pypi", "nuget", "golang", "gem", "composer", "cargo", "conan")
OS_PACKAGE = ("deb", "rpm", "apk", "alpine", "oci", "docker", "generic")
MAX_REMEDIATIONS = 10


class NexusIqConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str = Field(description="Nexus IQ URL, e.g. https://iq.example")
    verify_tls: bool = Field(True, description="Verify the server's certificate")
    applications: list[str] = Field(
        default_factory=lambda: ["*"], description="Application public ids it may read (globs)"
    )
    min_threat: int = Field(7, ge=1, le=10, description="Lowest policy threat level reported")


def build(config: NexusIqConfig, secrets: dict[str, str], transport: Any = None) -> HttpSource:
    user, password = secrets.get("user", ""), secrets.get("password", "")
    return HttpSource(config.base_url, name="Nexus IQ",
                      auth=(user, password) if user or password else None,
                      verify=config.verify_tls, transport=transport)  # fmt: skip


def purl_type(purl: str) -> str:
    return purl.removeprefix("pkg:").split("/", 1)[0].lower() if purl.startswith("pkg:") else ""


def owner_of(purl: str, direct: bool | None, fix: str | None, threat: int) -> tuple[str, str]:
    """Who acts on a finding: developer (app dependency), devops (base image / OS package),
    security (no fix: a waiver or compensating control is a risk decision)."""
    kind = purl_type(purl)
    if kind in OS_PACKAGE:
        return "devops", "OS package in the container image: move to a patched base image"
    if not fix:
        return "security", (
            "no fixed version exists: decide on a waiver or a compensating control"
            if threat >= 9 else "no fixed version yet: track it, or waive with a reason"
        )  # fmt: skip
    if kind in APP_DEPENDENCY or not kind:
        how = "upgrade it" if direct is not False else "upgrade the parent dependency or pin it"
        return "developer", f"application dependency: {how} to {fix}"
    return "developer", f"upgrade to {fix}"


async def _application(client: HttpSource, public_id: str) -> dict[str, Any]:
    apps = (await client.get("/api/v2/applications", {"publicId": public_id}) or {}).get(
        "applications"
    ) or []
    if not apps:
        raise ToolError(f"Nexus IQ has no application {public_id!r}")
    return apps[0]


async def _report(client: HttpSource, app: dict[str, Any], stage: str, scan: str) -> dict:
    reports = await client.get(f"/api/v2/reports/applications/{app['id']}") or []
    if scan:
        for r in reports:
            if (r.get("reportDataUrl") or "").rstrip("/").endswith(scan):
                return r
        raise ToolError(f"no report {scan} for {app['publicId']}")
    order = [stage] if stage else list(STAGES)
    for s in order:
        for r in reports:
            if r.get("stage") == s:
                return r
    raise ToolError(f"no {stage or 'policy'} report yet for {app['publicId']}")


async def _fix(client: HttpSource, app_id: str, stage: str, component: dict) -> str | None:
    body = (
        {"packageUrl": component.get("packageUrl")}
        if component.get("packageUrl")
        else {
            "hash": component.get("hash"),
            "componentIdentifier": component.get("componentIdentifier"),
        }
    )
    res = await client.post(f"/api/v2/components/remediation/application/{app_id}",
                            body, params={"stageId": stage}, ok_404=True)  # fmt: skip
    for change in ((res or {}).get("remediation") or {}).get("versionChanges") or []:
        if change.get("type") in ("next-no-violations", "next-non-failing"):
            purl = ((change.get("data") or {}).get("component") or {}).get("packageUrl") or ""
            return purl.rsplit("@", 1)[-1].split("?", 1)[0] or None
    return None


async def report(ctx: ToolContext, a: dict[str, Any]) -> str:
    client, config = ctx.client("nexus_iq", a.get("connector"))
    public_id, scan = "", ""
    if link := REPORT_LINK.search(a.get("report_url") or ""):
        public_id, scan = link.group(1), link.group(2)
    mapped = ctx.mapping("nexus_iq")
    public_id = a.get("application") or public_id or (mapped.application if mapped else "")
    if not public_id:
        raise ToolError("which application? the service has no Nexus IQ mapping")
    if not any(fnmatch(public_id, p) for p in config.applications):
        raise ToolError(f"application {public_id!r} is not in this connector's allowlist")
    stage = a.get("stage") or ""
    if stage and stage not in STAGES:
        raise ToolError(f"stage must be one of {', '.join(STAGES)}")
    min_threat = clamp(a.get("min_threat"), 1, 10, config.min_threat)

    app = await _application(client, public_id)
    rep = await _report(client, app, stage, scan)
    data_url = (rep.get("reportDataUrl") or "").lstrip("/")
    if not data_url.startswith("api/"):
        raise ToolError("Nexus IQ returned a report without a data URL")
    policy = await client.get(f"/{data_url.rstrip('/')}/policy")

    findings, counts, remediations = [], {"critical": 0, "severe": 0, "moderate": 0}, 0
    for comp in (policy or {}).get("components") or []:
        live = [v for v in comp.get("violations") or [] if not v.get("waived")]
        threat = max((v.get("policyThreatLevel") or 0 for v in live), default=0)
        if threat < min_threat:
            continue
        counts["critical" if threat >= 8 else "severe" if threat >= 4 else "moderate"] += 1
        reasons = " ".join(
            c.get("conditionReason") or c.get("conditionSummary") or ""
            for v in live for k in v.get("constraints") or [] for c in k.get("conditions") or []
        )  # fmt: skip
        ids = sorted({m.upper() if m.lower().startswith("cve") else m.lower()
                      for m in VULN_ID.findall(reasons)})  # fmt: skip
        fix = None
        if remediations < MAX_REMEDIATIONS:
            remediations += 1
            fix = await _fix(client, app["id"], rep.get("stage") or "build", comp)
        purl = comp.get("packageUrl") or ""
        direct = (comp.get("dependencyData") or {}).get("directDependency")
        owner, why = owner_of(purl, direct, fix, threat)
        findings.append({
            "component": comp.get("displayName") or purl,
            "cve": ", ".join(ids) or "(policy violation, no CVE)",
            "threat": threat,
            "policy": ", ".join(sorted({v.get("policyName") or "?" for v in live})),
            "dependency": "direct" if direct else "transitive" if direct is False else "unknown",
            "fix_version": fix,
            "owner": owner,
            "action": why,
        })  # fmt: skip
    findings.sort(key=lambda f: -f["threat"])
    by_owner: dict[str, int] = {}
    for f in findings:
        by_owner[f["owner"]] = by_owner.get(f["owner"], 0) + 1
    return as_text({
        "application": public_id, "stage": rep.get("stage"),
        "evaluated": rep.get("evaluationDate"),
        "report": (config.base_url.rstrip("/") + "/" + rep.get("reportHtmlUrl", "").lstrip("/"))
        if rep.get("reportHtmlUrl") else None,
        "min_threat": min_threat, "counts": counts, "by_owner": by_owner,
        "findings": findings[:25],
    })  # fmt: skip


async def test(_: Any, config: BaseModel, secrets: dict[str, str]) -> CheckResult:
    assert isinstance(config, NexusIqConfig)
    client = BUILDERS["nexus_iq"](config, secrets, None)
    try:
        apps = (await client.get("/api/v2/applications") or {}).get("applications") or []
        allowed = [a for a in apps if any(fnmatch(a.get("publicId", ""), p)
                                          for p in config.applications)]  # fmt: skip
        return CheckResult(True, f"Nexus IQ: {len(allowed)} of {len(apps)} applications allowed")
    except SourceError as exc:
        return CheckResult(False, str(exc))
    finally:
        await client.aclose()


BUILDERS["nexus_iq"] = build

TYPE = ConnectorType(
    runs_in="agent",
    name="nexus_iq",
    label="Sonatype Nexus IQ",
    description="Policy reports for CVE triage: vulnerable components, the version that fixes "
    "each, and whether a developer, DevOps or security should act. A user token with view "
    "access to the applications.",
    config_model=NexusIqConfig,
    secret_fields=("user", "password"),
    writes=False,
    test=test,
)

TOOLS = [
    Tool(
        "nexus_iq_report",
        "Triage an application's latest Nexus IQ policy report: each vulnerable component with "
        "its CVEs, threat level, the version that fixes it, and the owner (developer = app "
        "dependency, devops = base image / OS package, security = no fix, a risk decision). "
        "Accepts a report link from a Jenkins console.",
        schema({"application": {"type": "string", "description": "Public id; omit: the service's"},
                "report_url": {"type": "string",
                               "description": ".../ui/links/application/<id>/report/<scan>"},
                "stage": {"type": "string", "enum": list(STAGES)},
                "min_threat": {"type": "integer", "description": "1-10; default: the connector's"},
                "connector": connector_arg("Nexus IQ")}, []),
        report,
        connector_type="nexus_iq",
        label="Read the Nexus IQ report",
    ),
]  # fmt: skip
