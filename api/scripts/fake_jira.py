"""A tiny stand-in for Jira Data Center, for local development and end-to-end tests only.

It answers the REST v2 calls the portal makes (create issue, get issue), checks for a bearer
token, and keeps issues in memory. Open /browse/<KEY> in a browser to move an issue between
statuses, then watch the portal pick the change up.

    uvicorn scripts.fake_jira:app --port 8080
"""

import html
import itertools
import os
from typing import Any

from fastapi import FastAPI, Form, Header, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

app = FastAPI(title="Fake Jira Data Center")

PROJECTS = set(os.environ.get("FAKE_JIRA_PROJECTS", "OPS,DEVOPS,PLAT").split(","))
ISSUE_TYPES = {"Task", "Bug", "Story", "Epic"}
STATUSES = {
    "To Do": "new",
    "In Progress": "indeterminate",
    "In Review": "indeterminate",
    "Done": "done",
}
_counters: dict[str, "itertools.count[int]"] = {}
issues: dict[str, dict[str, Any]] = {}


def _new_key(project: str) -> str:
    counter = _counters.setdefault(project, itertools.count(1))
    return f"{project}-{next(counter)}"


def _issue_json(issue: dict[str, Any]) -> dict[str, Any]:
    return {
        "key": issue["key"],
        "fields": {
            "summary": issue["summary"],
            "status": {
                "name": issue["status"],
                "statusCategory": {"key": STATUSES[issue["status"]]},
            },
            "assignee": {"displayName": issue["assignee"]} if issue["assignee"] else None,
        },
    }


def _check_token(authorization: str | None) -> None:
    if not authorization or not authorization.startswith("Bearer ") or len(authorization) < 10:
        raise HTTPException(401, "Unauthorized")


def _error(status: int, errors: dict[str, str]) -> JSONResponse:
    return JSONResponse({"errorMessages": [], "errors": errors}, status_code=status)


@app.post("/rest/api/2/issue", status_code=201)
async def create_issue(body: dict[str, Any], authorization: str | None = Header(None)) -> Any:
    _check_token(authorization)
    fields = body.get("fields") or {}
    project = (fields.get("project") or {}).get("key", "")
    issue_type = (fields.get("issuetype") or {}).get("name", "")
    if project not in PROJECTS:
        return _error(400, {"project": f"project '{project}' does not exist"})
    if issue_type not in ISSUE_TYPES:
        return _error(400, {"issuetype": f"'{issue_type}' isn't a valid issue type"})
    if not fields.get("summary"):
        return _error(400, {"summary": "You must specify a summary of the issue."})
    key = _new_key(project)
    issues[key] = {
        "key": key,
        "summary": fields["summary"],
        "description": fields.get("description", ""),
        "status": "To Do",
        "assignee": None,
    }
    return {"id": str(len(issues)), "key": key, "self": f"/rest/api/2/issue/{key}"}


@app.get("/rest/api/2/issue/{key}")
async def get_issue(key: str, authorization: str | None = Header(None)) -> Any:
    _check_token(authorization)
    issue = issues.get(key.upper())
    if issue is None:
        return JSONResponse(
            {"errorMessages": ["Issue Does Not Exist"], "errors": {}}, status_code=404
        )
    return _issue_json(issue)


# --- test & demo helpers (not part of the real Jira API) ---------------------------------------


@app.post("/fake/issues/{key}/status")
async def set_status(key: str, body: dict[str, Any]) -> Any:
    issue = issues.get(key.upper())
    if issue is None or body.get("status") not in STATUSES:
        raise HTTPException(404, "no such issue or status")
    issue["status"] = body["status"]
    if "assignee" in body:
        issue["assignee"] = body["assignee"]
    return _issue_json(issue)


@app.post("/fake/issues")
async def seed_issue(body: dict[str, Any]) -> Any:
    project = body.get("project", "OPS")
    key = _new_key(project)
    issues[key] = {
        "key": key,
        "summary": body.get("summary", "Seeded issue"),
        "description": "",
        "status": body.get("status", "To Do"),
        "assignee": body.get("assignee"),
    }
    return _issue_json(issues[key])


@app.get("/browse/{key}", response_class=HTMLResponse)
async def browse(key: str) -> str:
    issue = issues.get(key.upper())
    if issue is None:
        return "<h1>Issue does not exist</h1>"
    buttons = "".join(
        f'<button name="status" value="{html.escape(s)}"'
        f"{' disabled' if s == issue['status'] else ''}>{html.escape(s)}</button> "
        for s in STATUSES
    )
    return f"""<!doctype html><html><head><title>{html.escape(key)} · Fake Jira</title>
<style>body{{font-family:system-ui;max-width:720px;margin:40px auto;color:#172b4d}}
.badge{{background:#dfe1e6;border-radius:4px;padding:2px 8px;font-size:13px}}
pre{{white-space:pre-wrap;background:#f4f5f7;padding:12px;border-radius:6px}}
button{{margin-right:6px;padding:6px 10px}}</style></head><body>
<p style="color:#6b778c">Fake Jira Data Center (local development only)</p>
<h1>{html.escape(key)}: {html.escape(issue["summary"])}</h1>
<p>Status: <span class="badge">{html.escape(issue["status"])}</span>
 · Assignee: {html.escape(issue["assignee"] or "Unassigned")}</p>
<form method="post" action="/browse/{html.escape(key)}/status">Move to: {buttons}</form>
<h3>Description</h3><pre>{html.escape(issue["description"] or "")}</pre></body></html>"""


@app.post("/browse/{key}/status")
async def browse_status(key: str, status: str = Form(...)) -> RedirectResponse:
    issue = issues.get(key.upper())
    if issue is not None and status in STATUSES:
        issue["status"] = status
    return RedirectResponse(f"/browse/{key}", status_code=303)


@app.get("/")
async def index() -> Any:
    return {"fake_jira": True, "issues": sorted(issues)}
