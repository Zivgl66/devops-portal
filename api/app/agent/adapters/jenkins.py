"""Jenkins, read-only: a build's result, causes, revision and changes, pipeline stages, and the
tail of its console (with the Nexus IQ report links it printed). Job triggers come with the
approval flow."""

import re
from datetime import UTC, datetime
from fnmatch import fnmatch
from typing import Any
from urllib.parse import quote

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
    tail_lines,
)
from app.connectors.types import CheckResult, ConnectorType

JOB_RE = re.compile(r"^[\w.@ -]+(/[\w.@ -]+)*$")
BUILD_ALIASES = ("lastBuild", "lastCompletedBuild", "lastFailedBuild", "lastSuccessfulBuild")
NEXUS_LINK = re.compile(r"https?://\S+/ui/links/application/\S+/report/[\w-]+")
ERROR_LINE = re.compile(r"\b(ERROR|FATAL|FAILED|FAILURE|Exception)\b|\berror:", re.I)
BUILD_TREE = (
    "number,result,building,timestamp,duration,url,displayName,"
    "actions[causes[shortDescription],parameters[name,value],lastBuiltRevision[SHA1]],"
    "changeSets[items[commitId,msg,author[fullName]]]"
)


class JenkinsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str = Field(description="Jenkins URL, e.g. https://jenkins.example")
    verify_tls: bool = Field(True, description="Verify the server's certificate")
    read_jobs: list[str] = Field(
        default_factory=lambda: ["*"],
        description="Jobs the agent may read (globs over the job path, e.g. team/*)",
    )


def build(config: JenkinsConfig, secrets: dict[str, str], transport: Any = None) -> HttpSource:
    user, token = secrets.get("user", ""), secrets.get("api_token", "")
    return HttpSource(
        config.base_url,
        name="Jenkins",
        auth=(user, token) if user or token else None,
        verify=config.verify_tls,
        transport=transport,
    )


def job_url(job: str) -> str:
    """team/checkout/main -> /job/team/job/checkout/job/main"""
    job = job.strip().strip("/")
    if not JOB_RE.match(job) or ".." in job:
        raise ToolError(f"invalid job path {job!r} (use folder/job, e.g. team/checkout/main)")
    return "".join(f"/job/{quote(part, safe='')}" for part in job.split("/"))


def _target(ctx: ToolContext, a: dict[str, Any]) -> tuple[HttpSource, str, str]:
    client, config = ctx.client("jenkins", a.get("connector"))
    mapped = ctx.mapping("jenkins")
    job = (a.get("job") or (mapped.job if mapped else "")).strip().strip("/")
    if not job:
        raise ToolError("which job? the service has no Jenkins mapping")
    if not any(fnmatch(job, p) for p in config.read_jobs):
        raise ToolError(f"job {job!r} is not in this connector's allowlist")
    raw = str(a.get("build") or "lastBuild")
    if raw not in BUILD_ALIASES and not raw.isdigit():
        raise ToolError(f"build must be a number or one of {', '.join(BUILD_ALIASES)}")
    return client, job, f"{job_url(job)}/{raw}"


def _iso(ms: Any) -> str | None:
    return datetime.fromtimestamp(ms / 1000, UTC).isoformat() if isinstance(ms, int) else None


def summarize(b: dict[str, Any]) -> dict[str, Any]:
    actions = [x for x in b.get("actions") or [] if x]
    pick = lambda key: [v for x in actions for v in x.get(key) or []]  # noqa: E731
    revision = next(
        (x["lastBuiltRevision"].get("SHA1") for x in actions if x.get("lastBuiltRevision")), None
    )
    changes = [
        {
            "commit": (i.get("commitId") or "")[:12],
            "author": (i.get("author") or {}).get("fullName"),
            "message": (i.get("msg") or "")[:200],
        }
        for cs in b.get("changeSets") or []
        for i in cs.get("items") or []
    ]
    return {
        "build": b.get("number"),
        "url": b.get("url"),
        "result": "BUILDING" if b.get("building") else b.get("result"),
        "started": _iso(b.get("timestamp")),
        "duration_s": round((b.get("duration") or 0) / 1000),
        "causes": [c.get("shortDescription") for c in pick("causes")],
        "parameters": {p.get("name"): p.get("value") for p in pick("parameters")},
        "revision": revision,
        "changes": changes[:10],
    }


async def get_build(ctx: ToolContext, a: dict[str, Any]) -> str:
    client, job, path = _target(ctx, a)
    out = {"job": job, **summarize(await client.get(f"{path}/api/json", {"tree": BUILD_TREE}))}
    # pipeline stages (only for Pipeline jobs with the stage view plugin)
    stages = await client.get(f"{path}/wfapi/describe", ok_404=True)
    if stages:
        out["stages"] = [
            {"name": s.get("name"), "status": s.get("status"),
             "duration_s": round((s.get("durationMillis") or 0) / 1000)}
            for s in stages.get("stages") or []
        ][:30]  # fmt: skip
    history = await client.get(
        f"{job_url(job)}/api/json",
        {"tree": "lastSuccessfulBuild[number],lastFailedBuild[number],"
                 "builds[number,result]{0,5}"},
    )  # fmt: skip
    out["job_history"] = {
        "last_successful": (history.get("lastSuccessfulBuild") or {}).get("number"),
        "last_failed": (history.get("lastFailedBuild") or {}).get("number"),
        "recent": [f"#{b.get('number')} {b.get('result')}" for b in history.get("builds") or []],
    }
    return as_text(out)


async def console_tail(ctx: ToolContext, a: dict[str, Any]) -> str:
    client, job, path = _target(ctx, a)
    lines = clamp(a.get("lines"), 10, 300, 120)
    text = await client.get(f"{path}/consoleText", text=True) or ""
    head = [f"job {job}, build {a.get('build') or 'lastBuild'}: {len(text.splitlines())} lines"]
    links = sorted(set(NEXUS_LINK.findall(text)))
    if links:
        head.append("Nexus IQ reports: " + ", ".join(links))
    errors = [ln.strip()[:240] for ln in text.splitlines() if ERROR_LINE.search(ln)]
    if errors:
        head.append("First error lines:\n" + "\n".join(errors[:10]))
    return "\n".join(head) + "\n--- console tail ---\n" + tail_lines(text, lines)


async def test(_: Any, config: BaseModel, secrets: dict[str, str]) -> CheckResult:
    assert isinstance(config, JenkinsConfig)
    client = BUILDERS["jenkins"](config, secrets, None)
    try:
        me = await client.get("/me/api/json", {"tree": "id"})
        jobs = await client.get("/api/json", {"tree": "jobs[name]"})
        n = len((jobs or {}).get("jobs") or [])
        return CheckResult(True, f"Jenkins: signed in as {me.get('id', '?')}; {n} top-level jobs")
    except SourceError as exc:
        return CheckResult(False, str(exc))
    finally:
        await client.aclose()


BUILDERS["jenkins"] = build

TYPE = ConnectorType(
    name="jenkins",
    label="Jenkins",
    description="Build results, pipeline stages and console tails (with Nexus IQ report links) "
    "for the diagnosis agent. A user + API token with Overall/Read and Job/Read.",
    config_model=JenkinsConfig,
    secret_fields=("user", "api_token"),
    writes=False,
    test=test,
)

_ARGS = {
    "job": {"type": "string", "description": "Job path (folder/job); omit for the service's"},
    "build": {"type": "string",
              "description": "Build number or lastBuild/lastFailedBuild/lastSuccessfulBuild"},
    "connector": connector_arg("Jenkins"),
}  # fmt: skip

TOOLS = [
    Tool(
        "jenkins_build",
        "A Jenkins build: result, start time, duration, causes, parameters, the Git revision and "
        "changes it built, pipeline stages with their status, and the job's recent results.",
        schema(_ARGS, []),
        get_build,
        connector_type="jenkins",
        label="Checked the Jenkins build",
    ),
    Tool(
        "jenkins_console_tail",
        "The end of a build's console log, plus its first error lines and any Nexus IQ report "
        "links it printed.",
        schema({**_ARGS, "lines": {"type": "integer", "description": "10-300, default 120"}}, []),
        console_tail,
        connector_type="jenkins",
        label="Read the Jenkins console",
    ),
]  # fmt: skip
