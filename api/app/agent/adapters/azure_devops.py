"""Azure DevOps Server / TFS (and Services): read files and commits; propose a pull request from
the agent's own branch. Defaults to api-version 5.1 (Azure DevOps Server 2019). Never merges."""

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
from app.agent.adapters.bitbucket import FILE_CHARS, pr_schema, repo_of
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

ZERO = "0" * 40


class AzureDevOpsConfig(WritesConfig):
    model_config = ConfigDict(extra="forbid")

    collection_url: str = Field(
        description="Collection URL, e.g. https://tfs.example/tfs/DefaultCollection"
    )
    verify_tls: bool = Field(True, description="Verify the server's certificate")
    api_version: str = Field("5.1", description="5.1 = Azure DevOps Server 2019; 7.1 = Services")
    read_repos: list[str] = Field(
        default_factory=lambda: ["*"], description="project/repo globs the agent may read"
    )
    write_repos: list[WriteRule] = Field(
        default_factory=list,
        description='Where it may open PRs: [{"match": "Shop/*", "approval_mode": null}]',
    )
    max_files: int = Field(10, ge=1, le=50, description="Files per pull request")


class AzureClient(HttpSource):
    def __init__(self, config: AzureDevOpsConfig, pat: str, transport: Any = None) -> None:
        super().__init__(config.collection_url, name="Azure DevOps",
                         auth=("", pat) if pat else None, verify=config.verify_tls,
                         transport=transport)  # fmt: skip
        self.api_version = config.api_version

    async def api(self, method: str, path: str, params: dict | None = None, **kw: Any) -> Any:
        return await self.request(
            method, path, params={**(params or {}), "api-version": self.api_version}, **kw
        )


def build(config: AzureDevOpsConfig, secrets: dict[str, str], transport: Any = None) -> AzureClient:
    return AzureClient(config, secrets.get("pat", ""), transport)


def _repo(p: str, r: str) -> str:
    return f"/{quote(p, safe='')}/_apis/git/repositories/{quote(r, safe='')}"


def _readable(config: Any, p: str, r: str) -> None:
    if not any(fnmatch(f"{p}/{r}", g) for g in config.read_repos):
        raise ToolError(f"{p}/{r} is not in this connector's read allowlist")


def _version(ref: str) -> dict[str, str]:
    if not ref:
        return {}
    kind = "commit" if len(ref) == 40 and all(c in "0123456789abcdef" for c in ref) else "branch"
    return {"versionDescriptor.version": ref, "versionDescriptor.versionType": kind}


# --- read ------------------------------------------------------------------------------------


async def get_file(ctx: ToolContext, a: dict[str, Any]) -> str:
    client, config = ctx.client("azure_devops", a.get("connector"))
    p, r, branch = repo_of(ctx, "azure_devops", a)
    _readable(config, p, r)
    path = check_files([{"path": a.get("path", ""), "content": ""}])[0]["path"]
    ref = a.get("ref") or branch
    item = await client.api(
        "GET",
        f"{_repo(p, r)}/items",
        {"path": f"/{path}", "includeContent": "true", **_version(ref)},
    )
    text = (item or {}).get("content") or ""
    if len(text) > FILE_CHARS:
        text = text[:FILE_CHARS] + "\n[truncated]"
    return f"{p}/{r}:{path} at {ref or 'the default branch'}\n---\n{text}"


async def list_commits(ctx: ToolContext, a: dict[str, Any]) -> str:
    client, config = ctx.client("azure_devops", a.get("connector"))
    p, r, branch = repo_of(ctx, "azure_devops", a)
    _readable(config, p, r)
    params: dict[str, Any] = {"searchCriteria.$top": clamp(a.get("limit"), 1, 25, 10)}
    if ref := a.get("ref") or branch:
        params["searchCriteria.itemVersion.version"] = ref
    if a.get("path"):
        params["searchCriteria.itemPath"] = f"/{a['path'].lstrip('/')}"
    body = await client.api("GET", f"{_repo(p, r)}/commits", params)
    return as_text([
        {"commit": (c.get("commitId") or "")[:12], "author": (c.get("author") or {}).get("name"),
         "date": (c.get("author") or {}).get("date"),
         "message": (c.get("comment") or "").splitlines()[0][:200] if c.get("comment") else ""}
        for c in (body or {}).get("value") or []
    ])  # fmt: skip


# --- write: a pull request ----------------------------------------------------------------------


async def prepare_pr(ctx: ToolContext, conn: Any, a: dict[str, Any]) -> Proposal:
    config = conn.config
    p, r, branch = repo_of(ctx, "azure_devops", a)
    rule = rule_for(config.write_repos, f"{p}/{r}")
    changes = check_files(a.get("changes"), config.max_files)
    title, description = pr_text(ctx, a.get("title"), a.get("description"))
    base = (a.get("base") or branch or "").strip().removeprefix("refs/heads/")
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


async def _head(client: AzureClient, p: str, r: str, branch: str) -> str | None:
    refs = await client.api("GET", f"{_repo(p, r)}/refs", {"filter": f"heads/{branch}"})
    for ref in (refs or {}).get("value") or []:
        if ref.get("name") == f"refs/heads/{branch}":
            return ref.get("objectId")
    return None


async def execute_pr(client: AzureClient, config: Any, pl: dict[str, Any]) -> dict[str, Any]:
    p, r, branch = pl["project"], pl["repo"], pl["branch"]
    if not branch.startswith("portal-agent/"):
        raise ToolError("the agent only pushes to its own portal-agent/ branches")
    repo = await client.api("GET", _repo(p, r))
    base = pl.get("base") or (repo.get("defaultBranch") or "refs/heads/main").removeprefix(
        "refs/heads/"
    )
    start = await _head(client, p, r, base)
    if not start:
        raise ToolError(f"branch {base} not found in {p}/{r}")
    changes = []
    for c in pl["changes"]:
        exists = await client.api("GET", f"{_repo(p, r)}/items",
                                  {"path": f"/{c['path']}", **_version(start)},
                                  ok_404=True)  # fmt: skip
        changes.append(
            {
                "changeType": "edit" if exists is not None else "add",
                "item": {"path": f"/{c['path']}"},
                "newContent": {"content": c["content"], "contentType": "rawtext"},
            }
        )
    push = await client.api("POST", f"{_repo(p, r)}/pushes", json={
        "refUpdates": [{"name": f"refs/heads/{branch}", "oldObjectId": start}],
        "commits": [{"comment": f"{pl['title']} (diagnosis agent)", "changes": changes}],
    })  # fmt: skip
    pr = await client.api("POST", f"{_repo(p, r)}/pullrequests", json={
        "sourceRefName": f"refs/heads/{branch}", "targetRefName": f"refs/heads/{base}",
        "title": pl["title"], "description": pl["description"][:4000],
    })  # fmt: skip
    pr_id = pr.get("pullRequestId")
    web = f"{client.base_url}/{quote(p, safe='')}/_git/{quote(r, safe='')}/pullrequest/{pr_id}"
    head = ((push or {}).get("commits") or [{}])[0].get("commitId")
    return {"pr_id": pr_id, "pr_url": web, "branch": branch, "base": base, "head": head,
            "repository_id": repo.get("id")}  # fmt: skip


async def undo_pr(client: AzureClient, config: Any, pl: dict[str, Any], res: dict[str, Any]) -> str:
    p, r = pl["project"], pl["repo"]
    pr = await client.api("GET", f"{_repo(p, r)}/pullrequests/{res['pr_id']}")
    done = []
    if pr.get("status") == "active":
        await client.api("PATCH", f"{_repo(p, r)}/pullrequests/{res['pr_id']}",
                         json={"status": "abandoned"})  # fmt: skip
        done.append(f"abandoned pull request {res['pr_id']}")
    elif pr.get("status") == "completed":
        raise ToolError("the pull request was completed by someone; revert it in Azure DevOps")
    branch = res.get("branch", "")
    if branch.startswith("portal-agent/") and (head := await _head(client, p, r, branch)):
        await client.api("POST", f"{_repo(p, r)}/refs",
                         json=[{"name": f"refs/heads/{branch}", "oldObjectId": head,
                                "newObjectId": ZERO}])  # fmt: skip
        done.append(f"deleted branch {branch}")
    return "; ".join(done) or "nothing to undo"


async def test(_: Any, config: BaseModel, secrets: dict[str, str]) -> CheckResult:
    assert isinstance(config, AzureDevOpsConfig)
    client = BUILDERS["azure_devops"](config, secrets, None)
    try:
        projects = await client.api("GET", "/_apis/projects")
        n = len((projects or {}).get("value") or [])
        return CheckResult(True, f"Azure DevOps (api {config.api_version}): {n} projects"
                           + ("; changes allowed" if config.allow_writes else ""))  # fmt: skip
    except SourceError as exc:
        return CheckResult(False, str(exc))
    finally:
        await client.aclose()


BUILDERS["azure_devops"] = build

TYPE = ConnectorType(
    runs_in="agent",
    name="azure_devops",
    label="Azure DevOps / TFS",
    description="Read files and commits; with allow_writes, propose pull requests from the "
    "agent's own branch (never merges). A PAT with Code (read), plus Code (read & write) if "
    "changes are allowed. api_version 5.1 for Azure DevOps Server 2019.",
    config_model=AzureDevOpsConfig,
    secret_fields=("pat",),
    writes=True,
    test=test,
)

_REPO = {
    "project": {"type": "string", "description": "Project; omit for the service's repo"},
    "repo": {"type": "string", "description": "Repository name; omit for the service's"},
}

TOOLS = [
    Tool(
        "azure_devops_get_file",
        "A file from an Azure DevOps / TFS Git repository (the service's by default).",
        schema({**_REPO, "path": {"type": "string"}, "ref": {"type": "string"},
                "connector": connector_arg("Azure DevOps")}, ["path"]),
        get_file,
        connector_type="azure_devops",
        label="Read a file in Azure DevOps",
    ),
    Tool(
        "azure_devops_list_commits",
        "Recent commits of an Azure DevOps / TFS repository (optionally for one path).",
        schema({**_REPO, "ref": {"type": "string"}, "path": {"type": "string"},
                "limit": {"type": "integer"}, "connector": connector_arg("Azure DevOps")}, []),
        list_commits,
        connector_type="azure_devops",
        label="Listed Azure DevOps commits",
    ),
    write_tool(
        "azure_devops_open_pr",
        "Propose a pull request in Azure DevOps / TFS from a new portal-agent/ branch with the "
        "given files. A person approves it before anything is pushed. Never completes it.",
        pr_schema("Azure DevOps"),
        WriteSpec("azure_devops", prepare_pr, execute_pr, undo_pr),
        label="Proposed an Azure DevOps pull request",
    ),
]  # fmt: skip
