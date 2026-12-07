"""A deterministic stand-in for the LiteLLM proxy, for local development and tests only.

It speaks the two APIs the portal uses:

  POST /v1/messages     the Anthropic Messages API, including streaming (SSE) and tool use
  POST /embeddings      the OpenAI-style embeddings API the proxy exposes (also /v1/embeddings)

No model runs here. Replies are built from the request with simple rules, so tests can predict
them:

* a knowledge-base summary request (the system prompt starts "You write knowledge-base
  summaries") gets a JSON summary built from the ticket's "Title:", "Description:",
  "Root cause:" and "Resolution notes:" lines;
* a ticket-draft request (system prompt "You turn a support chat into a ticket draft...") gets
  a JSON draft built from the user's messages;
* a chat turn answers from the first <entry> in the <knowledge> block, or says it doesn't know;
* "Reply with exactly the word: X" -> X, "Count from 1 to 5" -> "1 2 3 4 5" (llm_smoke.py);
* with tools: the first turn calls the first tool, the turn after a tool_result answers in text;
* any text containing [[refuse]] gets stop_reason "refusal", except from the models listed in
  FAKE_LLM_NO_REFUSE_MODELS (default: claude-opus-4-8, the portal's default fallback).

Embeddings are a hashed bag of words (256 dimensions, unit length): texts that share words are
close, which is enough to exercise the similarity search.

    uvicorn scripts.fake_llm:app --port 8080
"""

import hashlib
import json
import math
import os
import re
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI(title="Fake LLM gateway")

DIMENSIONS = 256
NO_REFUSE = set(os.environ.get("FAKE_LLM_NO_REFUSE_MODELS", "claude-opus-4-8").split(","))
_STOP = (
    "a an and are as at be but by can do does for from has have how i in is it its my no not of "
    "on or our please so that the their them then there these this to us was we what when where "
    "which who why will with you your after before again still just"
)
STOPWORDS = set(_STOP.split())
# Counts every request, so tests can check what the portal sent.
calls: list[dict[str, Any]] = []


def _check_auth(authorization: str | None, x_api_key: str | None) -> None:
    if not (authorization or x_api_key):
        raise HTTPException(401, {"type": "error", "error": {"type": "authentication_error"}})


# --- embeddings ------------------------------------------------------------------------------


def words(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        if w in STOPWORDS or len(w) < 2:
            continue
        if len(w) > 4 and w.endswith("s"):
            w = w[:-1]
        out.append(w)
    return out


def embed(text: str, dimensions: int = DIMENSIONS) -> list[float]:
    vec = [0.0] * dimensions
    for w in words(text):
        h = int.from_bytes(hashlib.sha256(w.encode()).digest()[:4], "big")
        vec[h % dimensions] += 1.0 if h & 1 << 31 else -1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / norm, 6) for v in vec]


@app.post("/embeddings")
@app.post("/v1/embeddings")
async def embeddings(
    request: Request,
    authorization: str | None = Header(None),
) -> dict[str, Any]:
    _check_auth(authorization, None)
    body = await request.json()
    inputs = body.get("input")
    texts = [inputs] if isinstance(inputs, str) else list(inputs or [])
    calls.append({"endpoint": "embeddings", "body": body})
    dims = int(body.get("dimensions") or DIMENSIONS)
    return {
        "object": "list",
        "model": body.get("model", "fake-embed"),
        "data": [
            {"object": "embedding", "index": i, "embedding": embed(t, dims)}
            for i, t in enumerate(texts)
        ],
        "usage": {"prompt_tokens": sum(len(words(t)) for t in texts), "total_tokens": 0},
    }


# --- messages --------------------------------------------------------------------------------


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for block in content or []:
        if block.get("type") == "text":
            parts.append(block.get("text", ""))
        elif block.get("type") == "tool_result":
            inner = block.get("content")
            parts.append(inner if isinstance(inner, str) else _text(inner))
    return "\n".join(parts)


def _system(body: dict[str, Any]) -> str:
    system = body.get("system") or ""
    return system if isinstance(system, str) else _text(system)


def _line(text: str, label: str) -> str:
    match = re.search(rf"^{label}:[ \t]*(.*)$", text, re.MULTILINE | re.IGNORECASE)
    return match.group(1).strip() if match else ""


def _summary(user: str) -> str:
    title = _line(user, "Title")
    description = _line(user, "Description")
    cause = _line(user, "Root cause")
    notes = _line(user, "Resolution notes")
    return json.dumps(
        {
            "title": title or "Untitled problem",
            "problem": description or title,
            "cause": cause or "Not recorded.",
            "fix": notes or cause or "See the ticket.",
        }
    )


def _draft(messages: list[dict[str, Any]]) -> str:
    said = [_text(m["content"]) for m in messages if m["role"] == "user"]
    chat = re.search(r"<chat>(.*?)</chat>", "\n".join(said), re.DOTALL)
    if chat:  # the portal sends the transcript as "role: text" lines
        said = re.findall(r"^user: (.*)$", chat.group(1), re.MULTILINE) or said
    first = said[0] if said else "Help needed"
    return json.dumps(
        {
            "type": "problem",
            "title": first.strip().split("\n")[0][:80],
            "description": "\n\n".join(s.strip() for s in said),
            "priority": "P3",
        }
    )


def _chat(user: str) -> str:
    entry = re.search(r'<entry[^>]*title="([^"]*)"[^>]*>(.*?)</entry>', user, re.DOTALL)
    if entry is None:
        return (
            "I don't know how to fix that from past tickets. Please open a ticket and the DevOps "
            "team will take a look."
        )
    fix = _line(entry.group(2), "Fix") or "see the linked ticket"
    return f'This looks like a known issue ("{entry.group(1)}"). What fixed it before: {fix}'


def reply_for(body: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
    """(content blocks, stop_reason) for a Messages API request."""
    messages = body.get("messages") or []
    system = _system(body)
    last = messages[-1] if messages else {"role": "user", "content": ""}
    user = _text(last.get("content"))
    everything = system + "\n" + "\n".join(_text(m.get("content")) for m in messages)

    if "[[refuse]]" in everything and body.get("model") not in NO_REFUSE:
        return [], "refusal"

    if system.startswith("You are the DevOps portal's diagnosis agent"):
        return _agent(messages, body.get("tools") or [])

    tools = body.get("tools") or []
    last_is_tool_result = isinstance(last.get("content"), list) and any(
        b.get("type") == "tool_result" for b in last["content"]
    )
    if tools and not last_is_tool_result:
        tool = tools[0]
        props = (tool.get("input_schema") or {}).get("properties") or {}
        args = {k: f"fake-{k}" for k in props}
        return [
            {"type": "text", "text": "Let me check."},
            {"type": "tool_use", "id": f"toolu_{uuid.uuid4().hex[:20]}", "name": tool["name"],
             "input": args},
        ], "tool_use"  # fmt: skip
    if last_is_tool_result:
        return [{"type": "text", "text": f"The tool says: {user[:200]}"}], "end_turn"

    if system.startswith("You write knowledge-base summaries"):
        text = _summary(user)
    elif system.startswith("You turn a support chat into a ticket draft"):
        text = _draft(messages)
    elif m := re.search(r"Reply with exactly the word:\s*(\w+)", user):
        text = m.group(1)
    elif re.search(r"Count from 1 to 5", user):
        text = "1 2 3 4 5"
    else:
        text = _chat(user)
    return [{"type": "text", "text": text}], "end_turn"


def _tool_results(messages: list[dict[str, Any]]) -> dict[str, str]:
    """What each tool returned so far, by tool name (the last call wins)."""
    names: dict[str, str] = {}
    out: dict[str, str] = {}
    for m in messages:
        if not isinstance(m.get("content"), list):
            continue
        for b in m["content"]:
            if b.get("type") == "tool_use":
                names[b["id"]] = b["name"]
            elif b.get("type") == "tool_result":
                out[names.get(b.get("tool_use_id"), "?")] = _text(b.get("content"))
    return out


def _call(name: str, args: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
    block = {"type": "tool_use", "id": f"toolu_{uuid.uuid4().hex[:20]}", "name": name}
    block["input"] = args
    return [{"type": "text", "text": f"Checking {name}."}, block], "tool_use"


def _field(text: str, key: str) -> str | None:
    m = re.search(rf'"{key}": "([^"]+)"', text)
    return m.group(1) if m else None


def _worst_pod(pods_json: str) -> str:
    try:
        pods = json.loads(pods_json)
        worst = max(pods, key=lambda p: sum(c.get("restarts", 0) for c in p["containers"]))
        return worst.get("name", "")
    except (ValueError, TypeError, KeyError):
        return ""


def _plan(intro: str, done: dict[str, str]) -> list[tuple[str, dict[str, Any]]]:
    """The scripted investigation: one look per mapped system, Kubernetes in depth."""

    def mapped(kind: str) -> bool:
        return re.search(rf"(^|; |Where it runs: ){kind}:", intro, re.M) is not None

    ns = re.search(r"namespace=([a-z0-9-]+)", intro)
    selector = re.search(r"selector=([^\s;]+)", intro)
    cve = re.search(r"cve|nexus|vulnerab", intro, re.I) is not None
    plan: list[tuple[str, dict[str, Any]]] = []
    if mapped("argocd"):
        plan.append(("argocd_app_status", {}))
    if mapped("jenkins"):
        plan.append(("jenkins_build", {}))
        if cve:
            plan.append(("jenkins_console_tail", {"lines": 80}))
    if ns:
        namespace = ns.group(1)
        pod = _worst_pod(done.get("k8s_list_pods", ""))
        plan.append(("k8s_list_pods", {"namespace": namespace,
                                       **({"label_selector": selector.group(1)}
                                          if selector else {})}))  # fmt: skip
        if pod:
            plan.append(("k8s_pod_events", {"namespace": namespace, "pod": pod}))
            plan.append(("k8s_pod_logs", {"namespace": namespace, "pod": pod, "previous": True}))
    if mapped("prometheus"):
        plan.append(("prometheus_alerts", {}))
    if mapped("loki"):
        plan.append(("loki_query", {"query": '|= "ERROR"', "minutes": 60}))
    if mapped("elasticsearch"):
        plan.append(("es_search", {"query": "level:ERROR", "minutes": 60}))
    if mapped("cloudwatch"):
        plan.append(("cloudwatch_logs_insights", {
            "query": "fields @timestamp, @message | filter @message like /ERROR/ | limit 20",
            "minutes": 60}))  # fmt: skip
    if mapped("nexus_iq") and cve:
        plan.append(("nexus_iq_report", {}))
    return plan


def _evidence(done: dict[str, str]) -> list[str]:
    lines = []
    if "argocd_app_status" in done:
        a = done["argocd_app_status"]
        lines.append(f"- argocd: health {_field(a, 'health')}, sync {_field(a, 'sync')}, last "
                     f"deploy {_field(a, 'finished') or '?'}")  # fmt: skip
    if "jenkins_build" in done:
        b = done["jenkins_build"]
        lines.append(f"- jenkins: build {_field(b, 'url') or '?'} result {_field(b, 'result')}, "
                     f"change: {_field(b, 'message') or '?'}")  # fmt: skip
    if "jenkins_console_tail" in done:
        links = re.search(r"Nexus IQ reports: (\S+)", done["jenkins_console_tail"])
        if links:
            lines.append(f"- nexus iq report: {links.group(1).rstrip(',')}")
    pods = done.get("k8s_list_pods", "")
    if pods:
        reason = re.search(r'"reason": "([A-Za-z]+)"', pods)
        exit_reason = re.search(r'"last_exit": \{[^}]*"reason": "([A-Za-z]+)"', pods)
        lines.append(f"- pod state: {reason.group(1) if reason else '?'}, last exit: "
                     f"{exit_reason.group(1) if exit_reason else '?'}")  # fmt: skip
    events = done.get("k8s_pod_events", "")
    if events:
        event = re.search(r'"type": "Warning",\s*"reason": "[^"]*",\s*"message": "([^"]+)"', events)
        event = event or re.search(r'"message": "([^"]+)"', events)
        lines.append(f"- event: {event.group(1) if event else 'none'}")
    logs = [ln for ln in done.get("k8s_pod_logs", "").splitlines() if ln.strip()]
    if logs:
        lines.append(f"- last log line: `{logs[-1]}`")
    for tool, label in (
        ("prometheus_alerts", "alert"),
        ("loki_query", "loki"),
        ("es_search", "elasticsearch"),
        ("cloudwatch_logs_insights", "cloudwatch"),
    ):
        if tool in done:
            hit = re.search(r"(ERROR[ :][^\"\n]{0,120}|\"alertname\": \"[^\"]+\")", done[tool])
            found = hit.group(1) if hit else _field(done[tool], "message")
            lines.append(f"- {label}: {found or done[tool][:120]}")
    if "nexus_iq_report" in done:
        n = done["nexus_iq_report"]
        for cve_id, owner in re.findall(r'"cve": "([^"]+)".*?"owner": "([a-z]+)"', n, re.S)[:5]:
            lines.append(f"- {cve_id}: {owner}")
    return lines


def _agent(messages: list[dict[str, Any]], tools: list[dict[str, Any]]):
    """A scripted diagnosis that follows the service's mappings, then answers."""
    names = {t["name"] for t in tools}
    intro = _text(messages[0]["content"]) if messages else ""
    done = _tool_results(messages)
    for name, args in _plan(intro, done) + _changes(intro, done, names):
        if name in names and name not in done:
            return _call(name, args)
    if not done:
        text = "\n".join([
            "## Summary",
            "I couldn't look at the service: no cluster is mapped or reachable.",
            "## Evidence",
            "None.",
            "## Likely root cause",
            "Unknown.",
            "## Confidence",
            "low: no data.",
            "## Proposed fix",
            "1. Map the service to its cluster and namespace in Admin > Services (risk: low).",
        ])  # fmt: skip
        return [{"type": "text", "text": text}], "end_turn"
    pod = _worst_pod(done.get("k8s_list_pods", ""))
    pods = done.get("k8s_list_pods", "")
    reason = re.search(r'"reason": "([A-Za-z]+)"', pods)
    logs = [ln for ln in done.get("k8s_pod_logs", "").splitlines() if ln.strip()]
    log_line = logs[-1] if logs else ""
    if pod:
        summary = f"Pod `{pod}` keeps crashing ({reason.group(1) if reason else 'unknown state'})."
        cause = f"The container exits at startup: `{log_line or '(no log output)'}`."
    else:
        summary = "I looked at the service's mapped systems; see the evidence."
        cause = "See the evidence below."
    text = "\n".join([
        "## Summary", summary,
        "## Evidence", *_evidence(done),
        "## Likely root cause", cause,
        "## Confidence", "medium: the log line and the restart loop agree." if pod
        else "low: limited data.",
        "## Proposed fix",
        "1. Fix the configuration named in the log line and roll out again (risk: low).",
        *_proposed(done),
    ])  # fmt: skip
    return [{"type": "text", "text": text}], "end_turn"


VALUES_PATH = "deploy/values.yaml"


def _changes(intro: str, done: dict[str, str], names: set[str]) -> list[tuple[str, dict]]:
    """When the agent may propose changes: a PR restoring PAYMENTS_API_URL (read the file
    first), and a Jenkins run when the ticket asks for a redeploy."""
    steps: list[tuple[str, dict]] = []
    for kind in ("bitbucket", "azure_devops"):
        if f"{kind}_open_pr" not in names or not re.search(rf"(^|; |: ){kind}:", intro, re.M):
            continue
        steps.append((f"{kind}_get_file", {"path": VALUES_PATH}))
        current = done.get(f"{kind}_get_file", "").partition("\n---\n")[2]
        if current and "PAYMENTS_API_URL" not in current:
            fixed = current.replace(
                "env:\n", "env:\n  PAYMENTS_API_URL: https://payments.internal.example/api\n", 1
            )
            steps.append((f"{kind}_open_pr", {
                "title": "Restore PAYMENTS_API_URL for checkout-api",
                "description": "Revision a1b2c3d dropped PAYMENTS_API_URL from the environment; "
                               "checkout-api exits at startup without it. This puts it back.",
                "changes": [{"path": VALUES_PATH, "content": fixed}],
            }))  # fmt: skip
        break
    if "jenkins_trigger" in names and re.search(r"redeploy|rerun|re-run", intro, re.I):
        steps.append(("jenkins_trigger", {"parameters": {"ENV": "staging"}}))
    return steps


def _proposed(done: dict[str, str]) -> list[str]:
    lines = []
    for tool in ("bitbucket_open_pr", "azure_devops_open_pr", "jenkins_trigger"):
        out = done.get(tool, "")
        if m := re.search(r"(Proposed change #\d+|Change #\d+ was made)", out):
            lines.append(f"- {m.group(1)}: {tool.replace('_', ' ')} (needs approval if proposed).")
    return lines


def _usage(body: dict[str, Any], blocks: list[dict[str, Any]]) -> dict[str, int]:
    prompt = _system(body) + " ".join(_text(m.get("content")) for m in body.get("messages") or [])
    out = " ".join(b.get("text", "") for b in blocks)
    return {"input_tokens": max(1, len(prompt.split())), "output_tokens": len(out.split())}


def _message(body: dict[str, Any], blocks: list[dict[str, Any]], stop: str) -> dict[str, Any]:
    return {
        "id": f"msg_{uuid.uuid4().hex[:24]}",
        "type": "message",
        "role": "assistant",
        "model": body.get("model", "fake"),
        "content": blocks,
        "stop_reason": stop,
        "stop_sequence": None,
        "usage": _usage(body, blocks),
    }


def _sse(event: str, data: dict[str, Any]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()


async def _stream(body: dict[str, Any]) -> AsyncIterator[bytes]:
    blocks, stop = reply_for(body)
    message = _message(body, [], stop)
    usage = message.pop("usage")
    message["stop_reason"] = None
    start = {**message, "usage": {**usage, "output_tokens": 0}}
    yield _sse("message_start", {"type": "message_start", "message": start})
    for i, block in enumerate(blocks):
        opening = (
            {"type": "text", "text": ""} if block["type"] == "text" else {**block, "input": {}}
        )
        yield _sse(
            "content_block_start",
            {"type": "content_block_start", "index": i, "content_block": opening},
        )
        if block["type"] == "text":
            deltas = [
                {"type": "text_delta", "text": chunk}
                for chunk in re.findall(r"\S+\s*", block["text"])
            ]
        else:
            deltas = [{"type": "input_json_delta", "partial_json": json.dumps(block["input"])}]
        for delta in deltas:
            yield _sse(
                "content_block_delta", {"type": "content_block_delta", "index": i, "delta": delta}
            )
        yield _sse("content_block_stop", {"type": "content_block_stop", "index": i})
    out = sum(len(b.get("text", "").split()) for b in blocks)
    end = {"stop_reason": stop, "stop_sequence": None}
    yield _sse(
        "message_delta", {"type": "message_delta", "delta": end, "usage": {"output_tokens": out}}
    )
    yield _sse("message_stop", {"type": "message_stop"})


@app.post("/v1/messages", response_model=None)
async def messages(
    request: Request,
    authorization: str | None = Header(None),
    x_api_key: str | None = Header(None),
) -> JSONResponse | StreamingResponse:
    _check_auth(authorization, x_api_key)
    body = await request.json()
    calls.append({"endpoint": "messages", "body": body})
    if body.get("stream"):
        return StreamingResponse(_stream(body), media_type="text/event-stream")
    blocks, stop = reply_for(body)
    return JSONResponse(_message(body, blocks, stop))


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
