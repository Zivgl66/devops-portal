import { describe, expect, it } from "vitest";

import { applyEvent, parseSse, worthLookingUp, type ChatMessage } from "./assistant";
import { formFields, groupConnectors, statusLabel, type CatalogCategory, type ConnectorRow } from "./connectors";

describe("parseSse", () => {
  it("returns complete events and keeps the unfinished rest", () => {
    const { events, rest } = parseSse(
      'data: {"type":"session","session_id":"s1"}\n\ndata: {"type":"delta","text":"Hel"}\n\ndata: {"type":"del',
    );
    expect(events).toEqual([
      { type: "session", session_id: "s1" },
      { type: "delta", text: "Hel" },
    ]);
    expect(rest).toBe('data: {"type":"del');
  });

  it("handles CRLF and skips frames it can't read", () => {
    const { events } = parseSse(': ping\r\n\r\ndata: nope\r\n\r\ndata: {"type":"done","message_id":7}\r\n\r\n');
    expect(events).toEqual([{ type: "done", message_id: 7 }]);
  });
});

describe("applyEvent", () => {
  const blank: ChatMessage = { id: null, role: "assistant", content: "", rating: null, sources: [] };

  it("builds the answer from deltas, then takes the saved id", () => {
    let m = applyEvent(blank, { type: "delta", text: "Restart " });
    m = applyEvent(m, { type: "delta", text: "the runner." });
    m = applyEvent(m, { type: "done", message_id: 12 });
    expect(m).toMatchObject({ content: "Restart the runner.", id: 12 });
  });

  it("lets the server replace a declined answer", () => {
    const m = applyEvent({ ...blank, content: "partial" }, { type: "replace", text: "Please open a ticket." });
    expect(m.content).toBe("Please open a ticket.");
  });
});

describe("worthLookingUp", () => {
  it("waits for enough text", () => {
    expect(worthLookingUp("vpn", "")).toBe(false);
    expect(worthLookingUp("Staging deploy hangs", "")).toBe(true);
    expect(worthLookingUp("VPN", "it drops every few minutes since Monday")).toBe(true);
  });
});

describe("formFields", () => {
  it("turns a pydantic JSON schema into form fields", () => {
    const fields = formFields({
      properties: {
        provider: { enum: ["litellm", "anthropic"], default: "litellm", description: "where" },
        base_url: { type: "string", default: "" },
        retries: { type: "integer", default: 2 },
        verify_tls: { type: "boolean" },
      },
    });
    expect(fields.map((f) => [f.key, f.kind, f.default])).toEqual([
      ["provider", "enum", "litellm"],
      ["base_url", "string", ""],
      ["retries", "number", 2],
      ["verify_tls", "boolean", false],
    ]);
    expect(fields[0]).toMatchObject({ options: ["litellm", "anthropic"], help: "where" });
  });

  it("edits string lists as comma-separated text and structured values as JSON", () => {
    const fields = formFields({
      properties: {
        namespaces: { type: "array", items: { type: "string" } },
        trigger_jobs: { type: "array", items: { $ref: "#/$defs/Trigger" } },
        labels: { type: "object" },
      },
    });
    expect(fields.map((f) => [f.key, f.kind, f.default])).toEqual([
      ["namespaces", "list", []],
      ["trigger_jobs", "json", []],
      ["labels", "json", {}],
    ]);
  });
});

describe("groupConnectors", () => {
  const catalog = [
    { key: "ai", label: "AI", items: [
      { type: "llm", label: "LLM gateway", status: "built", phase: 4, description: "", read_tools: [], write_tools: [], config: [], secrets: [], notes: [], configurable: true },
      { type: "embeddings", label: "Embedding model", status: "built", phase: 4, description: "", read_tools: [], write_tools: [], config: [], secrets: [], notes: [], configurable: true },
    ] },
    { key: "source_control", label: "Source control", items: [
      { type: "bitbucket", label: "Bitbucket", status: "planned", phase: 5, description: "", read_tools: [], write_tools: ["open_pr"], config: [], secrets: [], notes: [], configurable: false },
    ] },
  ] as CatalogCategory[];
  const row = (name: string, type: string) =>
    ({ name, type, source: "ui", enabled: true, in_use: false, config: {}, secrets: {}, error: null, last_test: null }) as ConnectorRow;

  it("attaches connectors to their type and keeps planned types visible", () => {
    const groups = groupConnectors(catalog, [row("llm", "llm"), row("gw2", "llm")]);
    expect(groups.map((g) => g.key)).toEqual(["ai", "source_control"]);
    expect(groups[0].items[0].connectors.map((c) => c.name)).toEqual(["llm", "gw2"]);
    expect(groups[0].items[1].connectors).toEqual([]);
    expect(groups[1].items[0]).toMatchObject({ type: "bitbucket", configurable: false, connectors: [] });
    expect(statusLabel(groups[1].items[0])).toBe("Planned (Phase 5)");
  });

  it("never hides a connector of an unknown type", () => {
    const groups = groupConnectors(catalog, [row("odd", "mystery")]);
    expect(groups.at(-1)).toMatchObject({ key: "other", items: [{ type: "mystery" }] });
  });
});
