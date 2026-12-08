import { useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import {
  Check,
  ChevronRight,
  CircleAlert,
  ExternalLink,
  GitPullRequest,
  Play,
  Send,
  Square,
  Stethoscope,
  ThumbsDown,
  ThumbsUp,
  Undo2,
  Wrench,
  X,
} from "lucide-react";
import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";

import { useApi } from "../auth/useMe";
import {
  ACTION_STATUS,
  actionPending,
  RUN_STATUS,
  actionLink,
  describeStep,
  duration,
  isActive,
  parseSections,
  shareDraft,
  type AgentAction,
  type AgentRun,
  type AgentState,
  type AgentStep,
} from "../lib/agent";
import { ApiError } from "../lib/api";
import { Badge, Button, Card, CardHeader, ErrorBanner, Spinner, Textarea } from "./ui";

/** Inline `code` spans in otherwise plain text. */
function Inline({ text }: { text: string }) {
  const parts = text.split(/(`[^`]+`)/g);
  return (
    <>
      {parts.map((part, i) =>
        part.startsWith("`") && part.endsWith("`") && part.length > 2 ? (
          <code key={i} className="rounded bg-slate-100 px-1 py-0.5 font-mono text-[0.8em] text-slate-800">
            {part.slice(1, -1)}
          </code>
        ) : (
          <Fragment key={i}>{part}</Fragment>
        ),
      )}
    </>
  );
}

function Result({ markdown }: { markdown: string }) {
  return (
    <div className="space-y-3" data-testid="agent-result">
      {parseSections(markdown).map((s) => (
        <div key={s.title || "intro"}>
          {s.title && <h4 className="mb-1 text-xs font-semibold tracking-wide text-slate-500 uppercase">{s.title}</h4>}
          <p className="text-sm whitespace-pre-wrap text-slate-800">
            <Inline text={s.body} />
          </p>
        </div>
      ))}
    </div>
  );
}

function Step({ step }: { step: AgentStep }) {
  if (step.kind === "final") return null;
  if (step.kind === "thought") {
    return <li className="pl-6 text-sm text-slate-500 italic">{step.output}</li>;
  }
  if (step.kind === "error") {
    return (
      <li className="flex items-start gap-2 text-sm text-rose-700">
        <CircleAlert className="mt-0.5 size-4 shrink-0" aria-hidden /> {step.output}
      </li>
    );
  }
  return (
    <li>
      <details className="group">
        <summary className="flex cursor-pointer list-none items-center gap-2 text-sm text-slate-700 hover:text-slate-900">
          <ChevronRight className="size-4 shrink-0 text-slate-400 transition-transform group-open:rotate-90" aria-hidden />
          <Wrench className={clsx("size-3.5 shrink-0", step.is_error ? "text-rose-500" : "text-slate-400")} aria-hidden />
          <span className="min-w-0 truncate">{describeStep(step)}</span>
          {step.is_error && <Badge tone="rose">error</Badge>}
          {step.duration_ms !== null && (
            <span className="ml-auto shrink-0 text-xs text-slate-400 tabular-nums">{step.duration_ms} ms</span>
          )}
        </summary>
        <pre className="mt-2 ml-6 max-h-72 overflow-auto rounded-lg bg-[#101014] p-3 font-mono text-xs leading-relaxed text-[#e6e6ec] ring-1 ring-white/10">
          {step.output}
        </pre>
      </details>
    </li>
  );
}

type Call = (name: string, path: string) => Promise<boolean>;

/** One proposed change: what it would do (files or job parameters), and Approve / Reject / Undo. */
function Action({ action, busy, call }: { action: AgentAction; busy: string | null; call: Call }) {
  const status = ACTION_STATUS[action.status];
  const link = actionLink(action);
  const p = action.payload;
  const verb = (v: string) => `${v}-${action.id}`;
  const post = (v: string) => void call(verb(v), `/api/agent/actions/${action.id}/${v}`);
  return (
    <li className="space-y-2 rounded-lg p-3 ring-1 ring-slate-200" data-testid="agent-action">
      <div className="flex flex-wrap items-start gap-2">
        <GitPullRequest className="mt-0.5 size-4 shrink-0 text-slate-500" aria-hidden />
        <span className="min-w-0 flex-1 text-sm font-medium text-slate-800">
          #{action.number} {action.summary}
        </span>
        <Badge tone={status.tone}>{status.label}</Badge>
      </div>
      <div className="flex flex-wrap gap-x-3 gap-y-1 pl-6 text-xs text-slate-500">
        <span>{action.connector}</span>
        {p.branch && (
          <span>
            <code className="font-mono">{p.branch}</code> → <code className="font-mono">{p.base}</code>
          </span>
        )}
        {action.approval_mode === "auto" && <span>ran without approval (the connector's rule says auto)</span>}
        {action.decided_by && <span>decided by {action.decided_by}</span>}
        {action.undone_by && <span>undone by {action.undone_by}</span>}
      </div>
      {(p.changes?.length || p.parameters) && (
        <details className="group pl-6">
          <summary className="flex cursor-pointer list-none items-center gap-1 text-xs text-slate-600 hover:text-slate-900">
            <ChevronRight className="size-3.5 transition-transform group-open:rotate-90" aria-hidden />
            {p.changes ? `${p.changes.length} file(s)` : "Parameters"}
          </summary>
          {p.description && <p className="mt-2 text-xs whitespace-pre-wrap text-slate-600">{p.description}</p>}
          {p.changes?.map((c) => (
            <div key={c.path} className="mt-2">
              <div className="font-mono text-xs text-slate-600">{c.path}</div>
              <pre className="mt-1 max-h-60 overflow-auto rounded-lg bg-[#101014] p-3 font-mono text-xs text-[#e6e6ec] ring-1 ring-white/10">
                {c.content}
              </pre>
            </div>
          ))}
          {p.parameters && (
            <pre className="mt-2 rounded-lg bg-[#101014] p-3 font-mono text-xs text-[#e6e6ec] ring-1 ring-white/10">
              {Object.entries(p.parameters)
                .map(([k, v]) => `${k}=${v}`)
                .join("\n") || "(no parameters)"}
            </pre>
          )}
        </details>
      )}
      {action.error && <ErrorBanner>{action.error}</ErrorBanner>}
      {action.result?.undo && <p className="pl-6 text-xs text-slate-500">{action.result.undo}</p>}
      <div className="flex flex-wrap items-center gap-2 pl-6">
        {action.status === "proposed" && (
          <>
            <Button size="sm" busy={busy === verb("approve")} onClick={() => post("approve")}>
              <Check className="size-3.5" aria-hidden /> Approve
            </Button>
            <Button size="sm" variant="ghost" busy={busy === verb("reject")} onClick={() => post("reject")}>
              <X className="size-3.5" aria-hidden /> Reject
            </Button>
          </>
        )}
        {link && action.status === "done" && (
          <a
            href={link.href}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 text-sm text-brand-700 hover:underline"
          >
            {link.label} <ExternalLink className="size-3.5" aria-hidden />
          </a>
        )}
        {action.can_undo && (
          <Button size="sm" variant="secondary" busy={busy === verb("undo")} onClick={() => post("undo")}>
            <Undo2 className="size-3.5" aria-hidden /> Undo
          </Button>
        )}
      </div>
    </li>
  );
}

/** The read-only diagnosis agent on a ticket (team only): start it, watch its steps, then rate
 * the result or share an edited version with the requester. */
export function DiagnosisCard({ ticketKey }: { ticketKey: string }) {
  const api = useApi();
  const queryClient = useQueryClient();
  const queryKey = ["agent", ticketKey];
  const agent = useQuery({
    queryKey,
    queryFn: () => api<AgentState>(`/api/tickets/${ticketKey}/agent`),
    refetchInterval: (q) => {
      const latest = q.state.data?.runs[0];
      // a run in progress, or a change the agent container is still making
      return latest && (isActive(latest.status) || latest.actions.some(actionPending)) ? 1_500 : false;
    },
  });
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sharing, setSharing] = useState<string | null>(null);

  const run: AgentRun | undefined = agent.data?.runs[0];
  // when a run (or a change the agent makes) finishes, it lands on the ticket: refresh the activity
  const wasActive = useRef(false);
  useEffect(() => {
    const active = run ? isActive(run.status) || run.actions.some(actionPending) : false;
    if (wasActive.current && !active) void queryClient.invalidateQueries({ queryKey: ["ticket", ticketKey] });
    wasActive.current = active;
  }, [run, queryClient, ticketKey]);

  async function call(name: string, path: string, init: RequestInit = { method: "POST" }) {
    setBusy(name);
    setError(null);
    try {
      queryClient.setQueryData(queryKey, await api<AgentState>(path, init));
      return true;
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong");
      return false;
    } finally {
      setBusy(null);
    }
  }

  const data = agent.data;
  const status = run ? RUN_STATUS[run.status] : null;
  const canStart = data && data.enabled && data.llm_configured && !(run && isActive(run.status));
  const startButton = (label: string) => (
    <Button
      size="sm"
      variant={run ? "secondary" : "primary"}
      busy={busy === "start"}
      disabled={!canStart}
      onClick={() => void call("start", `/api/tickets/${ticketKey}/agent/runs`)}
    >
      <Play className="size-3.5" aria-hidden /> {label}
    </Button>
  );

  let body: ReactNode;
  if (agent.isPending) body = <Spinner />;
  else if (!data) body = <ErrorBanner>Couldn't load the diagnosis agent.</ErrorBanner>;
  else
    body = (
      <>
        {!data.enabled && (
          <p className="text-sm text-amber-700">An admin has switched the diagnosis agent off.</p>
        )}
        {data.enabled && !data.llm_configured && (
          <p className="text-sm text-slate-600">The LLM isn't configured, so the agent can't run.</p>
        )}
        {!run && data.enabled && data.llm_configured && (
          <p className="text-sm text-slate-600">
            The agent looks at where this ticket's service runs (pods, events, logs), read-only, and
            posts what it finds as an internal note with a proposed fix.
          </p>
        )}
        {error && <ErrorBanner>{error}</ErrorBanner>}
        {run && (
          <>
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500">
              <span>{run.trigger === "auto" ? "Started automatically" : `Started by ${run.requested_by ?? "someone"}`}</span>
              {run.started_at && <span>{duration(run)}</span>}
              <span>{run.tool_calls} tool calls</span>
            </div>
            {run.status === "queued" && <p className="text-sm text-slate-600">Waiting for a worker…</p>}
            {run.steps.some((s) => s.kind !== "final") && (
              <ol className="space-y-2" aria-label="Agent steps" data-testid="agent-steps">
                {run.steps.map((s) => (
                  <Step key={s.seq} step={s} />
                ))}
                {isActive(run.status) && run.status !== "queued" && (
                  <li className="flex items-center gap-2 pl-6 text-sm text-slate-500">
                    <span className="size-1.5 animate-pulse rounded-full bg-violet-500" aria-hidden /> Working…
                  </li>
                )}
              </ol>
            )}
            {run.error && run.status !== "cancelled" && <ErrorBanner>{run.error}</ErrorBanner>}
            {run.status === "cancelled" && <p className="text-sm text-slate-500">{run.error ?? "Cancelled."}</p>}
            {run.result && <Result markdown={run.result} />}
            {run.actions.length > 0 && (
              <div className="space-y-2">
                <h4 className="text-xs font-semibold tracking-wide text-slate-500 uppercase">Proposed changes</h4>
                <ul className="space-y-2" aria-label="Proposed changes">
                  {run.actions.map((a) => (
                    <Action
                      key={a.id}
                      action={a}
                      busy={busy}
                      call={async (name, path) => {
                        const ok = await call(name, path);
                        // approvals and undos are recorded on the ticket's timeline
                        void queryClient.invalidateQueries({ queryKey: ["ticket", ticketKey] });
                        return ok;
                      }}
                    />
                  ))}
                </ul>
              </div>
            )}
            {sharing !== null && (
              <div className="space-y-2 rounded-lg bg-slate-50 p-3 ring-1 ring-slate-200">
                <label className="text-xs font-medium text-slate-600" htmlFor="agent-share">
                  Public comment to the requester (edit before sending)
                </label>
                <Textarea id="agent-share" rows={7} value={sharing} onChange={(e) => setSharing(e.target.value)} />
                <div className="flex justify-end gap-2">
                  <Button size="sm" variant="ghost" onClick={() => setSharing(null)}>
                    Cancel
                  </Button>
                  <Button
                    size="sm"
                    busy={busy === "share"}
                    disabled={!sharing.trim()}
                    onClick={async () => {
                      const ok = await call("share", `/api/agent/runs/${run.id}/share`, {
                        method: "POST",
                        body: JSON.stringify({ body: sharing }),
                      });
                      if (ok) {
                        setSharing(null);
                        void queryClient.invalidateQueries({ queryKey: ["ticket", ticketKey] });
                      }
                    }}
                  >
                    <Send className="size-3.5" aria-hidden /> Post comment
                  </Button>
                </div>
              </div>
            )}
          </>
        )}
      </>
    );

  const rate = (rating: "up" | "down") =>
    run &&
    void call("rate", `/api/agent/runs/${run.id}/rating`, {
      method: "POST",
      body: JSON.stringify({ rating: run.rating === rating ? null : rating }),
    });

  return (
    <section data-testid="diagnosis-card">
      <Card>
        <CardHeader
          title={
            <span className="flex items-center gap-2">
              <Stethoscope className="size-4 text-slate-500" aria-hidden /> Diagnosis
            </span>
          }
          actions={status && <Badge tone={status.tone}>{status.label}</Badge>}
        />
        <div className="space-y-4 px-5 py-4">{body}</div>
        {data && (
          <div className="flex flex-wrap items-center gap-2 border-t border-slate-100 px-5 py-3">
            {run && isActive(run.status) ? (
              <Button
                size="sm"
                variant="secondary"
                busy={busy === "cancel"}
                disabled={run.status === "cancelling"}
                onClick={() => void call("cancel", `/api/agent/runs/${run.id}/cancel`)}
              >
                <Square className="size-3.5" aria-hidden /> Stop
              </Button>
            ) : (
              startButton(run ? "Run again" : "Run diagnosis")
            )}
            {run?.status === "succeeded" && (
              <>
                {!run.shared && sharing === null && (
                  <Button size="sm" variant="secondary" onClick={() => setSharing(shareDraft(run.result ?? ""))}>
                    <Send className="size-3.5" aria-hidden /> Share with requester
                  </Button>
                )}
                {run.shared && <Badge tone="emerald">Shared with the requester</Badge>}
                <span className="ml-auto flex items-center gap-1" role="group" aria-label="Rate this diagnosis">
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-pressed={run.rating === "up"}
                    aria-label="Helpful"
                    className={clsx(run.rating === "up" && "text-emerald-700")}
                    onClick={() => rate("up")}
                  >
                    <ThumbsUp className="size-4" aria-hidden />
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-pressed={run.rating === "down"}
                    aria-label="Not helpful"
                    className={clsx(run.rating === "down" && "text-rose-700")}
                    onClick={() => rate("down")}
                  >
                    <ThumbsDown className="size-4" aria-hidden />
                  </Button>
                </span>
              </>
            )}
          </div>
        )}
      </Card>
    </section>
  );
}
