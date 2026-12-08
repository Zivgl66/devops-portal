"""Bitbucket Data Center / Server: read files and commits; propose a pull request from the agent's
own branch (portal-agent/...). It never merges, and never pushes to an existing branch."""

from fnmatch import fnmatch
from typing import Any
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field

from app.agent.actions import (
    Proposal,
    WriteRule,
    WritesConfig,
    WriteSpec,
    branch_name,
    check_files,
    mode_of,
    pr_text,
    rule_for,
    write_tool,
)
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

FILE_CHARS = 40_000


class BitbucketConfig(WritesConfig):
    model_config = ConfigDict(extra="forbid")

    base_url: str = Field(description="Bitbucket URL, e.g. https://bitbucket.example")
    verify_tls: bool = Field(True, description="Verify the server's certificate")
    read_repos: list[str] = Field(
        default_factory=lambda: ["*"], description="PROJECT/repo globs the agent may read"
    )
    write_repos: list[WriteRule] = Field(
        default_factory=list,
        description='Where it may open PRs: [{"match": "SHOP/*", "approval_mode": null}]',
    )
    max_files: int = Field(10, ge=1, le=50, description="Files per pull request")


def build(config: BitbucketConfig, secrets: dict[str, str], transport: Any = None) -> HttpSource:
    token = secrets.get("token", "")
    return HttpSource(config.base_url, name="Bitbucket",
                      headers={"Authorization": f"Bearer {token}"} if token else {},
                      verify=config.verify_tls, transport=transport)  # fmt: skip


def repo_of(ctx: ToolContext, kind: str, a: dict[str, Any]) -> tuple[str, str, str]:
    """(project, repo, default branch) from the arguments or the service's mapping."""
    mapped = ctx.mapping(kind)
    project = (a.get("project") or (mapped.project if mapped else "")).strip()
    repo = (a.get("repo") or (mapped.repo if mapped else "")).strip()
    if not project or not repo:
        raise ToolError("which repository? the service has no mapping for it; pass project/repo")
    for part in (project, repo):
        if "/" in part or ".." in part:
            raise ToolError(f"invalid project or repo name {part!r}")
    branch = mapped.branch if mapped and mapped.repo == repo else ""
    return project, repo, branch


def _base(p: str, r: str) -> str:
    return f"/rest/api/1.0/projects/{quote(p, safe='')}/repos/{quote(r, safe='')}"


def _readable(config: Any, p: str, r: str) -> None:
    if not any(fnmatch(f"{p}/{r}", g) for g in config.read_repos):
        raise ToolError(f"{p}/{r} is not in this connector's read allowlist")


# --- read ------------------------------------------------------------------------------------


async def get_file(ctx: ToolContext, a: dict[str, Any]) -> str:
    client, config = ctx.client("bitbucket", a.get("connector"))
    p, r, branch = repo_of(ctx, "bitbucket", a)
    _readable(config, p, r)
    path = check_files([{"path": a.get("path", ""), "content": ""}])[0]["path"]
    ref = a.get("ref") or branch
    text = await client.get(f"{_base(p, r)}/raw/{quote(path)}", {"at": ref or None}, text=True)
    if len(text) > FILE_CHARS:
        text = text[:FILE_CHARS] + "\n[truncated]"
    return f"{p}/{r}:{path} at {ref or 'the default branch'}\n---\n{text}"


async def list_commits(ctx: ToolContext, a: dict[str, Any]) -> str:
    client, config = ctx.client("bitbucket", a.get("connector"))
    p, r, branch = repo_of(ctx, "bitbucket", a)
    _readable(config, p, r)
    limit = clamp(a.get("limit"), 1, 25, 10)
    params = {"until": a.get("ref") or branch or None, "path": a.get("path") or None,
              "limit": limit}  # fmt: skip
    body = await client.get(f"{_base(p, r)}/commits", params)
    return as_text([
        {"commit": c.get("displayId"), "author": (c.get("author") or {}).get("name"),
         "time_ms": c.get("authorTimestamp"),
         "message": (c.get("message") or "").splitlines()[0][:200] if c.get("message") else ""}
        for c in (body or {}).get("values") or []
    ])  # fmt: skip


# --- write: a pull request ----------------------------------------------------------------------


async def prepare_pr(ctx: ToolContext, conn: Any, a: dict[str, Any]) -> Proposal:
    config = conn.config
    p, r, branch = repo_of(ctx, "bitbucket", a)
    rule = rule_for(config.write_repos, f"{p}/{r}")
    changes = check_files(a.get("changes"), config.max_files)
    title, description = pr_text(ctx, a.get("title"), a.get("description"))
    base = (a.get("base") or branch or "").strip()
    new = branch_name(ctx)
    files = ", ".join(c["path"] for c in changes)
    return Proposal(
        target=f"{p}/{r}",
        summary=f"Open a pull request in {p}/{r} from {new} into {base or 'the default branch'}: "
        f'"{title}" (changes {files})',
        payload={
            "project": p,
            "repo": r,
            "base": base,
            "branch": new,
            "title": title,
            "description": description,
            "changes": changes,
        },  # fmt: skip
        approval_mode=mode_of(config, rule),
    )


async def execute_pr(client: HttpSource, config: Any, pl: dict[str, Any]) -> dict[str, Any]:
    p, r, branch = pl["project"], pl["repo"], pl["branch"]
    if not branch.startswith("portal-agent/"):
        raise ToolError("the agent only pushes to its own portal-agent/ branches")
    base = pl.get("base") or (await client.get(f"{_base(p, r)}/branches/default"))["displayId"]
    found = await client.get(f"{_base(p, r)}/branches", {"filterText": base, "limit": 50})
    start = next((b["latestCommit"] for b in (found or {}).get("values") or []
                  if b.get("displayId") == base), None)  # fmt: skip
    if not start:
        raise ToolError(f"branch {base} not found in {p}/{r}")
    await client.post(
        f"/rest/branch-utils/1.0/projects/{quote(p, safe='')}/repos/{quote(r, safe='')}/branches",
        {"name": branch, "startPoint": start},
    )
    head = start
    for change in pl["changes"]:
        exists = await client.get(
            f"{_base(p, r)}/raw/{quote(change['path'])}",
            {"at": f"refs/heads/{branch}"},
            text=True,
            ok_404=True,
        )
        data = {"message": f"{pl['title']}\n\n{change['path']} (diagnosis agent)",
                "branch": branch}  # fmt: skip
        if exists is not None:
            data["sourceCommitId"] = head
        commit = await client.request(
            "PUT", f"{_base(p, r)}/browse/{quote(change['path'])}", data=data,
            files={"content": (change["path"].rsplit("/", 1)[-1], change["content"].encode())},
        )  # fmt: skip
        head = (commit or {}).get("id") or head
    repo_ref = {"slug": r, "project": {"key": p}}
    pr = await client.post(f"{_base(p, r)}/pull-requests", {
        "title": pl["title"], "description": pl["description"],
        "fromRef": {"id": f"refs/heads/{branch}", "repository": repo_ref},
        "toRef": {"id": f"refs/heads/{base}", "repository": repo_ref},
    })  # fmt: skip
    url = next(iter((pr.get("links") or {}).get("self") or [{}]), {}).get("href")
    return {"pr_id": pr.get("id"), "pr_url": url, "branch": branch, "base": base, "head": head}


async def undo_pr(client: HttpSource, config: Any, pl: dict[str, Any], res: dict[str, Any]) -> str:
    p, r = pl["project"], pl["repo"]
    pr = await client.get(f"{_base(p, r)}/pull-requests/{res['pr_id']}")
    done = []
    if pr.get("state") == "OPEN":
        await client.post(f"{_base(p, r)}/pull-requests/{res['pr_id']}/decline",
                          {}, params={"version": pr.get("version", 0)})  # fmt: skip
        done.append(f"declined pull request #{res['pr_id']}")
    elif pr.get("state") == "MERGED":
        raise ToolError("the pull request was merged by someone; revert it in Bitbucket")
    if res.get("branch", "").startswith("portal-agent/"):
        await client.request(
            "DELETE",
            f"/rest/branch-utils/1.0/projects/{quote(p, safe='')}/repos/{quote(r, safe='')}"
            "/branches",
            json={"name": f"refs/heads/{res['branch']}", "dryRun": False},
        )
        done.append(f"deleted branch {res['branch']}")
    return "; ".join(done) or "nothing to undo"


async def test(_: Any, config: BaseModel, secrets: dict[str, str]) -> CheckResult:
    assert isinstance(config, BitbucketConfig)
    client = BUILDERS["bitbucket"](config, secrets, None)
    try:
        props = await client.get("/rest/api/1.0/application-properties")
        repos = await client.get("/rest/api/1.0/repos", {"limit": 100})
        n = len((repos or {}).get("values") or [])
        return CheckResult(True, f"Bitbucket {props.get('version', '?')}; {n} repositories visible"
                           + ("; changes allowed" if config.allow_writes else ""))  # fmt: skip
    except SourceError as exc:
        return CheckResult(False, str(exc))
    finally:
        await client.aclose()


BUILDERS["bitbucket"] = build

TYPE = ConnectorType(
    runs_in="agent",
    name="bitbucket",
    label="Bitbucket Data Center",
    description="Read files and commits; with allow_writes, propose pull requests from the "
    "agent's own branch (never merges). An HTTP access token: repo read, plus repo write "
    "on the write_repos if allowed.",
    config_model=BitbucketConfig,
    secret_fields=("token",),
    writes=True,
    test=test,
)

REPO_ARGS = {
    "project": {"type": "string", "description": "Project key; omit for the service's repo"},
    "repo": {"type": "string", "description": "Repository slug; omit for the service's"},
}
CHANGES = {
    "type": "array",
    "items": {"type": "object", "properties": {"path": {"type": "string"},
                                               "content": {"type": "string"}},
              "required": ["path", "content"]},
    "description": "Each file's path and its whole new content",
}  # fmt: skip


def pr_schema(kind: str) -> dict[str, Any]:
    return schema(
        {
            **REPO_ARGS,
            "title": {"type": "string"},
            "description": {"type": "string", "description": "What and why (markdown)"},
            "base": {"type": "string", "description": "Target branch; omit = default"},
            "changes": CHANGES,
            "connector": connector_arg(kind),
        },
        ["title", "description", "changes"],
    )


TOOLS = [
    Tool(
        "bitbucket_get_file",
        "A file from a Bitbucket repository (the service's by default), at a branch or commit.",
        schema({**REPO_ARGS, "path": {"type": "string"}, "ref": {"type": "string"},
                "connector": connector_arg("Bitbucket")}, ["path"]),
        get_file,
        connector_type="bitbucket",
        label="Read a file in Bitbucket",
    ),
    Tool(
        "bitbucket_list_commits",
        "Recent commits of a Bitbucket repository (optionally for one path).",
        schema({**REPO_ARGS, "ref": {"type": "string"}, "path": {"type": "string"},
                "limit": {"type": "integer"}, "connector": connector_arg("Bitbucket")}, []),
        list_commits,
        connector_type="bitbucket",
        label="Listed Bitbucket commits",
    ),
    write_tool(
        "bitbucket_open_pr",
        "Propose a pull request in Bitbucket from a new portal-agent/ branch with the given "
        "files. A person approves it before anything is pushed. Never merges.",
        pr_schema("Bitbucket"),
        WriteSpec("bitbucket", prepare_pr, execute_pr, undo_pr),
        label="Proposed a Bitbucket pull request",
    ),
]  # fmt: skip
