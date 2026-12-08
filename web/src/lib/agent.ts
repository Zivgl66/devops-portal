import type { Tone } from "./tickets";

export type RunStatus = "queued" | "running" | "cancelling" | "succeeded" | "failed" | "cancelled";

export interface AgentStep {
  seq: number;
  kind: "thought" | "tool_call" | "final" | "error";
  tool: string | null;
  input: Record<string, unknown> | null;
  output: string | null;
  is_error: boolean;
  duration_ms: number | null;
  created_at: string;
}

export interface AgentRun {
  id: string;
  ticket: string;
  status: RunStatus;
  trigger: "manual" | "auto";
  requested_by: string | null;
  model: string | null;
  result: string | null;
  error: string | null;
  tool_calls: number;
  input_tokens: number;
  output_tokens: number;
  rating: "up" | "down" | null;
  shared: boolean;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  steps: AgentStep[];
  actions: AgentAction[];
}

export type ActionStatus =
  | "proposed"
  | "approved"
  | "running"
  | "done"
  | "failed"
  | "rejected"
  | "undoing"
  | "undone"
  | "expired";

export interface FileChange {
  path: string;
  content: string;
}

/** A change the agent proposed (a PR, a Jenkins run). Nothing happens until a person approves it,
 * unless the connector's rule says approval_mode "auto". */
export interface AgentAction {
  id: string;
  number: number;
  connector: string;
  connector_type: string;
  tool: string;
  target: string;
  summary: string;
  payload: {
    branch?: string;
    base?: string;
    title?: string;
    description?: string;
    changes?: FileChange[];
    job?: string;
    parameters?: Record<string, string>;
    [key: string]: unknown;
  };
  status: ActionStatus;
  approval_mode: "required" | "auto";
  result: { pr_url?: string; queue_url?: string; job_url?: string; undo?: string; [key: string]: unknown } | null;
  error: string | null;
  decided_by: string | null;
  decided_at: string | null;
  undone_by: string | null;
  undone_at: string | null;
  created_at: string;
  can_undo: boolean;
}

export const ACTION_STATUS: Record<ActionStatus, { label: string; tone: Tone }> = {
  proposed: { label: "Waiting for approval", tone: "amber" },
  approved: { label: "Approved, starting…", tone: "violet" },
  running: { label: "Running…", tone: "violet" },
  done: { label: "Done", tone: "emerald" },
  failed: { label: "Failed", tone: "rose" },
  rejected: { label: "Rejected", tone: "slate" },
  undoing: { label: "Undoing…", tone: "violet" },
  undone: { label: "Undone", tone: "slate" },
  expired: { label: "Expired", tone: "slate" },
};

/** Where an approved change can be seen: the PR, or the Jenkins job. */
export function actionLink(action: AgentAction): { href: string; label: string } | null {
  const r = action.result;
  if (!r) return null;
  if (typeof r.pr_url === "string") return { href: r.pr_url, label: "Open pull request" };
  if (typeof r.job_url === "string") return { href: r.job_url, label: "Open Jenkins job" };
  return null;
}

export interface AgentState {
  enabled: boolean;
  llm_configured: boolean;
  runs: AgentRun[];
}

export interface AdminAgent {
  enabled: boolean;
  runs: AgentRun[];
}

export const RUN_STATUS: Record<RunStatus, { label: string; tone: Tone }> = {
  queued: { label: "Queued", tone: "sky" },
  running: { label: "Investigating…", tone: "violet" },
  cancelling: { label: "Stopping…", tone: "amber" },
  succeeded: { label: "Done", tone: "emerald" },
  failed: { label: "Failed", tone: "rose" },
  cancelled: { label: "Cancelled", tone: "slate" },
};

/** The agent container still has to finish these (the card keeps polling). */
export function actionPending(action: AgentAction): boolean {
  return action.status === "approved" || action.status === "running" || action.status === "undoing";
}

export function isActive(status: RunStatus): boolean {
  return status === "queued" || status === "running" || status === "cancelling";
}

const TOOL_LABELS: Record<string, string> = {
  service_info: "Looked up where the service runs",
  get_ticket: "Read the ticket",
  similar_tickets: "Searched past fixes",
  k8s_list_pods: "Listed pods",
  k8s_pod_events: "Read pod events",
  k8s_deployment_status: "Checked the deployment",
  k8s_pod_logs: "Read container logs",
  argocd_app_status: "Checked the Argo CD app",
  jenkins_build: "Checked the Jenkins build",
  jenkins_console_tail: "Read the Jenkins console",
  prometheus_query: "Queried Prometheus",
  prometheus_query_range: "Queried a Prometheus range",
  prometheus_alerts: "Checked firing alerts",
  loki_query: "Searched Loki logs",
  es_search: "Searched Elasticsearch",
  cloudwatch_logs_insights: "Queried CloudWatch Logs",
  cloudwatch_metric: "Read a CloudWatch metric",
  aws_describe: "Described AWS resources",
  nexus_iq_report: "Read the Nexus IQ report",
  bitbucket_get_file: "Read a file in Bitbucket",
  bitbucket_list_commits: "Listed Bitbucket commits",
  bitbucket_open_pr: "Proposed a Bitbucket pull request",
  azure_devops_get_file: "Read a file in Azure DevOps",
  azure_devops_list_commits: "Listed Azure DevOps commits",
  azure_devops_open_pr: "Proposed an Azure DevOps pull request",
  jenkins_trigger: "Proposed a Jenkins run",
};

/** One line per tool call: a readable verb plus the arguments that matter. */
export function describeStep(step: AgentStep): string {
  if (step.kind !== "tool_call" || !step.tool) return step.kind;
  const label = TOOL_LABELS[step.tool] ?? step.tool;
  const input = step.input ?? {};
  const bits: string[] = [];
  for (const key of ["namespace", "pod", "deployment", "label_selector", "app", "job", "build", "query", "index", "repo", "path"]) {
    const value = input[key];
    if (typeof value === "string" && value) bits.push(value);
  }
  if (input.previous === true) bits.push("previous run");
  return bits.length ? `${label}: ${bits.join(" · ")}` : label;
}

export interface Section {
  title: string;
  body: string;
}

/** Split the agent's markdown answer into its "## " sections (text before the first heading is
 * kept as an untitled section). */
export function parseSections(markdown: string): Section[] {
  const sections: Section[] = [];
  let current: Section = { title: "", body: "" };
  for (const line of markdown.split("\n")) {
    const heading = /^#{1,3}\s+(.+)$/.exec(line.trim());
    if (heading) {
      if (current.title || current.body.trim()) sections.push(current);
      current = { title: heading[1].trim(), body: "" };
    } else {
      current.body += `${line}\n`;
    }
  }
  if (current.title || current.body.trim()) sections.push(current);
  return sections.map((s) => ({ title: s.title, body: s.body.trim() }));
}

/** A starting text for "share with the requester": summary and fix, without internal evidence. */
export function shareDraft(markdown: string): string {
  const sections = parseSections(markdown);
  const pick = (name: string) =>
    sections.find((s) => s.title.toLowerCase().startsWith(name))?.body ?? "";
  const summary = pick("summary");
  const fix = pick("proposed fix");
  const parts = [summary && `What we found: ${summary}`, fix && `What we're doing about it:\n${fix}`];
  return parts.filter(Boolean).join("\n\n") || markdown;
}

export function duration(run: AgentRun): string {
  if (!run.started_at) return "";
  const end = run.finished_at ? Date.parse(run.finished_at) : Date.now();
  const seconds = Math.max(0, Math.round((end - Date.parse(run.started_at)) / 1000));
  return seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
}
