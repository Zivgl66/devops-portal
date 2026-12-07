import { describe, expect, it } from "vitest";

import {
  actionLink,
  describeStep,
  duration,
  isActive,
  parseSections,
  shareDraft,
  type AgentAction,
  type AgentRun,
  type AgentStep,
} from "./agent";

const RESULT = `## Summary
Pod \`checkout-api\` keeps crashing.
## Evidence
- event: Back-off restarting
## Likely root cause
Missing PAYMENTS_API_URL.
## Confidence
medium
## Proposed fix
1. Set PAYMENTS_API_URL (risk: low).`;

function step(over: Partial<AgentStep>): AgentStep {
  return {
    seq: 1, kind: "tool_call", tool: "k8s_pod_logs", input: {}, output: "", is_error: false,
    duration_ms: 5, created_at: "2026-12-07T10:00:00Z", ...over,
  };
}

describe("agent helpers", () => {
  it("splits the answer into sections", () => {
    const s = parseSections(RESULT);
    expect(s.map((x) => x.title)).toEqual([
      "Summary", "Evidence", "Likely root cause", "Confidence", "Proposed fix",
    ]);
    expect(s[0].body).toBe("Pod `checkout-api` keeps crashing.");
  });

  it("keeps text before the first heading", () => {
    expect(parseSections("intro\n## A\nb")).toEqual([
      { title: "", body: "intro" },
      { title: "A", body: "b" },
    ]);
  });

  it("drafts a requester-friendly share without the evidence", () => {
    const draft = shareDraft(RESULT);
    expect(draft).toContain("What we found: Pod");
    expect(draft).toContain("Set PAYMENTS_API_URL");
    expect(draft).not.toContain("Back-off");
    expect(shareDraft("just text")).toBe("just text");
  });

  it("describes tool calls", () => {
    expect(describeStep(step({ input: { namespace: "shop", pod: "p-1", previous: true } }))).toBe(
      "Read container logs: shop · p-1 · previous run",
    );
    expect(describeStep(step({ tool: "get_ticket" }))).toBe("Read the ticket");
    expect(describeStep(step({ tool: "mystery" }))).toBe("mystery");
  });

  it("knows which runs are still going", () => {
    expect(isActive("queued") && isActive("running") && isActive("cancelling")).toBe(true);
    expect(isActive("succeeded") || isActive("failed") || isActive("cancelled")).toBe(false);
  });

  it("formats durations", () => {
    const run = { started_at: "2026-12-07T10:00:00Z", finished_at: "2026-12-07T10:01:05Z" } as AgentRun;
    expect(duration(run)).toBe("1m 5s");
    expect(duration({ ...run, started_at: null })).toBe("");
  });
});

describe("proposed changes", () => {
  it("links to the PR, or the Jenkins job, once it ran", () => {
    const action = { result: null } as AgentAction;
    expect(actionLink(action)).toBeNull();
    expect(actionLink({ ...action, result: { pr_url: "https://bb/pr/1" } })).toEqual({
      href: "https://bb/pr/1",
      label: "Open pull request",
    });
    expect(actionLink({ ...action, result: { queue_url: "q", job_url: "https://j/job/x/" } })?.label).toBe(
      "Open Jenkins job",
    );
  });

  it("describes the write tools", () => {
    const step = { kind: "tool_call", tool: "bitbucket_open_pr", input: { repo: "checkout-api" } } as unknown as AgentStep;
    expect(describeStep(step)).toBe("Proposed a Bitbucket pull request: checkout-api");
  });
});
