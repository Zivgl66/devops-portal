"""Jenkins, read-only: a build's result, causes, revision and changes, pipeline stages, and the
tail of its console (with the Nexus IQ report links it printed). Job triggers come with the
approval flow."""

import re
from datetime import UTC, datetime
from fnmatch import fnmatch
from typing import Any
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field

from app.agent.actions import ApprovalMode, Proposal, WritesConfig, WriteSpec, write_tool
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


class JenkinsTrigger(BaseModel):
    """A job the agent may run, and the parameter values it may pass."""

    model_config = ConfigDict(extra="forbid")

    job: str = Field(min_length=1, description="Job path glob, e.g. shop/*/deploy")
    parameters: dict[str, list[str]] = Field(
        default_factory=dict,
        description='Allowed values per parameter; ["*"] = any value. Others are refused.',
    )
    approval_mode: ApprovalMode | None = Field(None, description="Overrides the connector's")


class JenkinsConfig(WritesConfig):
    model_config = ConfigDict(extra="forbid")

    base_url: str = Field(description="Jenkins URL, e.g. https://jenkins.example")
    verify_tls: bool = Field(True, description="Verify the server's certificate")
    read_jobs: list[str] = Field(
        default_factory=lambda: ["*"],
        description="Jobs the agent may read (globs over the job path, e.g. team/*)",
    )
    trigger_jobs: list[JenkinsTrigger] = Field(
        default_factory=list,
        description='Jobs it may run: [{"job": "shop/*", "parameters": {"ENV": ["staging"]}}]',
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


# --- write: run an allowlisted job --------------------------------------------------------------

QUEUE_ID = re.compile(r"/queue/item/(\d+)")


async def prepare_trigger(ctx: ToolContext, conn: Any, a: dict[str, Any]) -> Proposal:
    config = conn.config
    mapped = ctx.mapping("jenkins")
    job = (a.get("job") or (mapped.job if mapped else "")).strip().strip("/")
    if not job:
        raise ToolError("which job? the service has no Jenkins mapping")
    job_url(job)  # validates the path
    rule = next((t for t in config.trigger_jobs if fnmatch(job, t.job)), None)
    if rule is None:
        allowed = ", ".join(t.job for t in config.trigger_jobs) or "none"
        raise ToolError(f"job {job!r} is not in this connector's trigger allowlist ({allowed})")
    params = a.get("parameters") or {}
    if not isinstance(params, dict):
        raise ToolError("parameters must be an object of name: value")
    clean: dict[str, str] = {}
    for name, value in params.items():
        allowed = rule.parameters.get(name)
        value = str(value)
        if allowed is None:
            raise ToolError(f"parameter {name!r} is not allowed for {job}")
        if "*" not in allowed and value not in allowed:
            raise ToolError(f"{name}={value!r} is not allowed (allowed: {', '.join(allowed)})")
        clean[name] = value
    shown = ", ".join(f"{k}={v}" for k, v in clean.items())
    return Proposal(
        target=f"job {job}",
        summary=f"Run Jenkins job {job}" + (f" with {shown}" if shown else ""),
        payload={"job": job, "parameters": clean},
        approval_mode=rule.approval_mode or config.approval_mode,
    )


async def _crumb(client: HttpSource) -> dict[str, str]:
    crumb = await client.get("/crumbIssuer/api/json", ok_404=True)
    return {crumb["crumbRequestField"]: crumb["crumb"]} if crumb else {}


async def execute_trigger(client: HttpSource, config: Any, pl: dict[str, Any]) -> dict[str, Any]:
    path = job_url(pl["job"]) + ("/buildWithParameters" if pl["parameters"] else "/build")
    resp = await client.request("POST", path, data=pl["parameters"] or None,
                                headers=await _crumb(client), response=True)  # fmt: skip
    location = resp.headers.get("location", "")
    match = QUEUE_ID.search(location)
    if not match:
        raise ToolError(f"Jenkins accepted the run but returned no queue item ({location!r})")
    return {"queue_id": int(match.group(1)), "queue_url": location,
            "job_url": f"{client.base_url}{job_url(pl['job'])}/"}  # fmt: skip


async def undo_trigger(client: HttpSource, config: Any, pl: dict, res: dict[str, Any]) -> str:
    item = await client.get(f"/queue/item/{res['queue_id']}/api/json", ok_404=True)
    build = ((item or {}).get("executable") or {}).get("url")
    if build:
        status = await client.get(f"{client.path_of(build).rstrip('/')}/api/json",
                                  {"tree": "building,result"})  # fmt: skip
        if not status.get("building"):
            raise ToolError(f"the build already finished ({status.get('result')}); nothing to stop")
        await client.request("POST", f"{client.path_of(build).rstrip('/')}/stop",
                             headers=await _crumb(client))  # fmt: skip
        return f"stopped build {build}"
    if item is None or item.get("cancelled"):
        return "the queued run was already gone"
    await client.request("POST", "/queue/cancelItem", params={"id": res["queue_id"]},
                         headers=await _crumb(client))  # fmt: skip
    return f"cancelled queued run {res['queue_id']}"


BUILDERS["jenkins"] = build

TYPE = ConnectorType(
    runs_in="agent",
    name="jenkins",
    label="Jenkins",
    description="Build results, pipeline stages and console tails (with Nexus IQ report links) "
    "for the diagnosis agent; with allow_writes, runs of allowlisted jobs. A user + API token "
    "with Overall/Read and Job/Read (and Job/Build on the trigger_jobs).",
    config_model=JenkinsConfig,
    secret_fields=("user", "api_token"),
    writes=True,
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
    write_tool(
        "jenkins_trigger",
        "Propose a run of an allowlisted Jenkins job with allowed parameter values (e.g. a "
        "redeploy or a rebuild). A person approves it before it starts.",
        schema({"job": {"type": "string", "description": "Job path; omit for the service's"},
                "parameters": {"type": "object", "description": "Parameter name: value"},
                "connector": connector_arg("Jenkins")}, []),
        WriteSpec("jenkins", prepare_trigger, execute_trigger, undo_trigger),
        label="Proposed a Jenkins run",
    ),
]  # fmt: skip
