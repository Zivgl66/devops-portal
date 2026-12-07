import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Power, Stethoscope, ThumbsDown, ThumbsUp } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { useApi, useMe } from "../auth/useMe";
import { Badge, Button, Card, CardHeader, DataTable, EmptyState, ErrorBanner, PageHeader, Spinner } from "../components/ui";
import { RUN_STATUS, duration, type AdminAgent } from "../lib/agent";
import { ApiError } from "../lib/api";
import { formatDateTime, timeAgo } from "../lib/tickets";

/** Recent diagnosis runs across tickets; admins also get the kill switch. */
export function DiagnosisPage() {
  const api = useApi();
  const me = useMe();
  const queryClient = useQueryClient();
  const agent = useQuery({
    queryKey: ["agent-runs"],
    queryFn: () => api<AdminAgent>("/api/agent"),
    refetchInterval: 5_000,
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const isAdmin = me.role === "admin";

  async function toggle(enabled: boolean) {
    setBusy(true);
    setError(null);
    try {
      queryClient.setQueryData(
        ["agent-runs"],
        await api<AdminAgent>("/api/admin/agent", { method: "PUT", body: JSON.stringify({ enabled }) }),
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't change the switch");
    } finally {
      setBusy(false);
    }
  }

  const runs = agent.data?.runs ?? [];
  const rated = runs.filter((r) => r.rating);
  const helpful = rated.filter((r) => r.rating === "up").length;
  const done = runs.filter((r) => r.status === "succeeded").length;
  const failed = runs.filter((r) => r.status === "failed").length;

  return (
    <>
      <PageHeader
        title="Diagnosis agent"
        subtitle="Read-only investigations of tickets: where the service runs, its pods, events and logs. Results land as internal notes."
      />
      {error && <ErrorBanner>{error}</ErrorBanner>}
      {agent.isPending ? (
        <Spinner />
      ) : !agent.data ? (
        <ErrorBanner>Couldn't load the agent's runs.</ErrorBanner>
      ) : (
        <div className="space-y-6">
          <Card>
            <CardHeader
              title={
                <span className="flex items-center gap-2">
                  <Power className="size-4 text-slate-500" aria-hidden /> Status
                </span>
              }
              actions={
                agent.data.enabled ? <Badge tone="emerald">On</Badge> : <Badge tone="rose">Switched off</Badge>
              }
            />
            <div className="flex flex-wrap items-center gap-x-8 gap-y-3 px-5 py-4 text-sm">
              <div>
                <div className="text-2xl font-semibold text-slate-900 tabular-nums">{done}</div>
                <div className="text-xs text-slate-500">diagnoses (last 50 runs)</div>
              </div>
              <div>
                <div className="text-2xl font-semibold text-slate-900 tabular-nums">{failed}</div>
                <div className="text-xs text-slate-500">failed</div>
              </div>
              <div>
                <div className="text-2xl font-semibold text-slate-900 tabular-nums">
                  {rated.length ? `${Math.round((helpful / rated.length) * 100)}%` : "—"}
                </div>
                <div className="text-xs text-slate-500">rated helpful ({rated.length} rated)</div>
              </div>
              {isAdmin && (
                <div className="ml-auto max-w-sm text-right">
                  <Button
                    variant={agent.data.enabled ? "danger" : "primary"}
                    busy={busy}
                    onClick={() => void toggle(!agent.data.enabled)}
                  >
                    <Power className="size-4" aria-hidden /> {agent.data.enabled ? "Switch off" : "Switch on"}
                  </Button>
                  <p className="mt-1 text-xs text-slate-500">
                    {agent.data.enabled
                      ? "Kill switch: drops queued runs and stops running ones at their next step."
                      : "No runs start until it's back on."}
                  </p>
                </div>
              )}
            </div>
          </Card>

          {runs.length === 0 ? (
            <Card>
              <EmptyState icon={Stethoscope} title="No runs yet">
                Open a ticket and press <strong>Run diagnosis</strong>, or turn on auto-run for a ticket
                type in Admin › Ticket types.
              </EmptyState>
            </Card>
          ) : (
            <DataTable head={["Ticket", "Status", "Started by", "Tools", "Tokens", "Took", "Rating", "When"]}>
              {runs.map((r) => (
                <tr key={r.id}>
                  <td>
                    <Link to={`/tickets/${r.ticket}`} className="font-mono text-brand-700 hover:underline">
                      {r.ticket}
                    </Link>
                  </td>
                  <td>
                    <Badge tone={RUN_STATUS[r.status].tone}>{RUN_STATUS[r.status].label}</Badge>
                  </td>
                  <td className="text-slate-700">{r.trigger === "auto" ? "Auto-run" : (r.requested_by ?? "—")}</td>
                  <td className="tabular-nums">{r.tool_calls}</td>
                  <td className="text-slate-600 tabular-nums">
                    {(r.input_tokens + r.output_tokens).toLocaleString()}
                  </td>
                  <td className="text-slate-600 tabular-nums">{duration(r) || "—"}</td>
                  <td>
                    {r.rating === "up" ? (
                      <ThumbsUp className="size-4 text-emerald-600" aria-label="Helpful" />
                    ) : r.rating === "down" ? (
                      <ThumbsDown className="size-4 text-rose-600" aria-label="Not helpful" />
                    ) : (
                      <span className="text-slate-400">—</span>
                    )}
                  </td>
                  <td className="text-slate-600">
                    <time dateTime={r.created_at} title={formatDateTime(r.created_at)}>
                      {timeAgo(r.created_at)}
                    </time>
                  </td>
                </tr>
              ))}
            </DataTable>
          )}
        </div>
      )}
    </>
  );
}
