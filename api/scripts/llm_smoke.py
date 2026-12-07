"""Check that the configured LLM endpoint supports everything the portal will use.

Run from api/:   uv run python scripts/llm_smoke.py
Configuration:   PORTAL_LLM_* in the environment or ../.env (see .env.example)

Required checks (exit code 1 if any fails):
  basic      a plain Messages API call
  tools      a tool-use round trip (the diagnosis agent depends on this)
  streaming  streamed text (the chat widget depends on this)
Optional checks (reported, never fail the run):
  effort     output_config.effort passes through the proxy
  embeddings the proxy's OpenAI-style /embeddings endpoint (litellm provider only)
"""

import argparse
import asyncio
import json
import sys
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import anthropic  # noqa: E402
import httpx  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.llm.client import make_llm_client  # noqa: E402

POD_TOOL = {
    "name": "get_pod_status",
    "description": "Get the status of a Kubernetes pod.",
    "input_schema": {
        "type": "object",
        "properties": {
            "namespace": {"type": "string"},
            "pod": {"type": "string"},
        },
        "required": ["namespace", "pod"],
        "additionalProperties": False,
    },
}


def text_of(message: anthropic.types.Message) -> str:
    return "".join(b.text for b in message.content if b.type == "text").strip()


async def check_basic(client, model: str) -> str:
    msg = await client.messages.create(
        model=model,
        max_tokens=2000,
        messages=[{"role": "user", "content": "Reply with exactly the word: pong"}],
    )
    if msg.stop_reason == "refusal":
        raise RuntimeError("model refused a trivial request")
    reply = text_of(msg)
    if "pong" not in reply.lower():
        raise RuntimeError(f"unexpected reply: {reply!r}")
    usage = msg.usage
    return f"reply={reply!r} model={msg.model} in={usage.input_tokens} out={usage.output_tokens}"


async def check_tools(client, model: str) -> str:
    messages = [
        {
            "role": "user",
            "content": "Is pod api-7f9c in namespace payments healthy? Use the tool to check.",
        }
    ]
    first = await client.messages.create(
        model=model, max_tokens=4000, tools=[POD_TOOL], messages=messages
    )
    calls = [b for b in first.content if b.type == "tool_use"]
    if first.stop_reason != "tool_use" or not calls:
        raise RuntimeError(f"expected a tool call, got stop_reason={first.stop_reason}")
    call = calls[0]
    messages.append({"role": "assistant", "content": first.content})
    messages.append(
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": call.id,
                    "content": json.dumps(
                        {"phase": "CrashLoopBackOff", "restarts": 14, "lastExit": "OOMKilled"}
                    ),
                }
            ],
        }
    )
    second = await client.messages.create(
        model=model, max_tokens=4000, tools=[POD_TOOL], messages=messages
    )
    answer = text_of(second)
    if not answer:
        raise RuntimeError(f"no answer after tool result (stop_reason={second.stop_reason})")
    return f"called {call.name}({json.dumps(call.input)}) -> answer: {answer[:120]!r}"


async def check_streaming(client, model: str) -> str:
    chunks: list[str] = []
    async with client.messages.stream(
        model=model,
        max_tokens=2000,
        messages=[{"role": "user", "content": "Count from 1 to 5, separated by spaces."}],
    ) as stream:
        async for text in stream.text_stream:
            chunks.append(text)
        final = await stream.get_final_message()
    if not chunks:
        raise RuntimeError("no streamed text arrived")
    return f"{len(chunks)} chunks, final={text_of(final)!r}"


async def check_effort(client, model: str) -> str:
    msg = await client.messages.create(
        model=model,
        max_tokens=2000,
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": "Reply with exactly the word: ok"}],
    )
    return f"reply={text_of(msg)!r}"


async def check_embeddings(base_url: str, api_key: str, model: str) -> str:
    async with httpx.AsyncClient(timeout=30) as http:
        resp = await http.post(
            f"{base_url.rstrip('/')}/embeddings",
            headers={"Authorization": f"Bearer {api_key}"},
            json={"model": model, "input": ["pod is crash looping after deploy"]},
        )
    resp.raise_for_status()
    vector = resp.json()["data"][0]["embedding"]
    return f"dimensions={len(vector)}"


async def run(
    name: str, fn: Callable[[], Awaitable[str]], required: bool, results: dict[str, bool]
) -> None:
    started = time.perf_counter()
    try:
        detail = await fn()
        ok = True
    except Exception as exc:  # report every failure, keep going
        detail, ok = f"{type(exc).__name__}: {exc}", False
    took = time.perf_counter() - started
    tag = "PASS" if ok else ("FAIL" if required else "WARN")
    print(f"[{tag}] {name:<10} ({took:4.1f}s) {detail}")
    results[name] = ok or not required


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--model", help="override PORTAL_LLM_MODEL")
    args = parser.parse_args()

    settings = get_settings()
    model = args.model or settings.llm_model
    print(f"provider={settings.llm_provider} base_url={settings.llm_base_url or '-'} model={model}")
    client = make_llm_client(settings)

    results: dict[str, bool] = {}
    await run("basic", lambda: check_basic(client, model), True, results)
    await run("tools", lambda: check_tools(client, model), True, results)
    await run("streaming", lambda: check_streaming(client, model), True, results)
    await run("effort", lambda: check_effort(client, model), False, results)
    if settings.llm_provider == "litellm" and settings.llm_embedding_model:
        key = settings.llm_api_key.get_secret_value()
        await run(
            "embeddings",
            lambda: check_embeddings(settings.llm_base_url, key, settings.llm_embedding_model),
            False,
            results,
        )
    else:
        print("[SKIP] embeddings (needs provider=litellm and PORTAL_LLM_EMBEDDING_MODEL)")

    ok = all(results.values())
    print("\nAll required checks passed." if ok else "\nSome required checks FAILED.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
