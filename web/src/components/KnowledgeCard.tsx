import { useQuery, useQueryClient } from "@tanstack/react-query";
import { BookOpenCheck, RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";

import { useApi } from "../auth/useMe";
import { ApiError } from "../lib/api";
import type { KbSummary } from "../lib/assistant";
import { Badge, Button, Card, CardHeader, ErrorBanner, Field, Input, Spinner, Textarea } from "./ui";

const STATUS: Record<KbSummary["status"], { label: string; tone: "slate" | "amber" | "emerald" | "rose" | "sky" }> = {
  none: { label: "No summary", tone: "slate" },
  pending: { label: "Drafting…", tone: "sky" },
  draft: { label: "Draft: needs review", tone: "amber" },
  approved: { label: "In the knowledge base", tone: "emerald" },
  failed: { label: "Drafting failed", tone: "rose" },
};

/** Review the assistant's problem -> cause -> fix summary of a resolved ticket (team only). */
export function KnowledgeCard({ ticketKey }: { ticketKey: string }) {
  const api = useApi();
  const queryClient = useQueryClient();
  const queryKey = ["kb", ticketKey];
  const kb = useQuery({
    queryKey,
    queryFn: () => api<KbSummary>(`/api/tickets/${ticketKey}/kb`),
    refetchInterval: (q) => (q.state.data?.status === "pending" ? 3_000 : false),
  });
  const [form, setForm] = useState({ title: "", problem: "", cause: "", fix: "", shareable: true });
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const data = kb.data;
  useEffect(() => {
    if (data && data.status !== "pending") {
      setForm({ title: data.title, problem: data.problem, cause: data.cause, fix: data.fix, shareable: data.shareable });
    }
  }, [data]);

  async function save(approve: boolean) {
    setBusy(approve ? "approve" : "save");
    setError(null);
    try {
      const out = await api<KbSummary>(`/api/tickets/${ticketKey}/kb`, {
        method: "PUT",
        body: JSON.stringify({ ...form, approve }),
      });
      queryClient.setQueryData(queryKey, out);
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(0, "Couldn't save the summary"));
    } finally {
      setBusy(null);
    }
  }

  async function redraft() {
    setBusy("redraft");
    try {
      queryClient.setQueryData(
        queryKey,
        await api<KbSummary>(`/api/tickets/${ticketKey}/kb/redraft`, { method: "POST" }),
      );
    } finally {
      setBusy(null);
    }
  }

  const status = data ? STATUS[data.status] : null;
  return (
    <section data-testid="kb-card">
    <Card>
      <CardHeader
        title={
          <span className="flex items-center gap-2">
            <BookOpenCheck className="size-4 text-slate-500" aria-hidden /> Knowledge base
          </span>
        }
        actions={status && <Badge tone={status.tone}>{status.label}</Badge>}
      />
      <div className="space-y-4 px-5 py-4">
        {kb.isPending && <Spinner />}
        {data?.status === "pending" && (
          <p className="text-sm text-slate-600">
            {data.assistant_configured
              ? "The assistant is drafting a summary of this fix. It shows up here in a moment."
              : "The assistant isn't configured, so nothing will be drafted. Write the summary below."}
          </p>
        )}
        {data && (data.status !== "pending" || !data.assistant_configured) && (
          <>
            <p className="text-sm text-slate-600">
              Approved summaries are what the assistant suggests to people with the same problem.
              {data.reviewed_by && data.status === "approved" && <> Approved by {data.reviewed_by.name}.</>}
            </p>
            {data.last_error && <ErrorBanner>{data.last_error}</ErrorBanner>}
            {error && <ErrorBanner>{error.message}</ErrorBanner>}
            <Field label="Title" required error={error?.fields.title}>
              {(a) => <Input {...a} value={form.title} maxLength={200} onChange={(e) => setForm({ ...form, title: e.target.value })} />}
            </Field>
            <Field label="Problem" required help="What the requester saw.">
              {(a) => <Textarea {...a} rows={2} value={form.problem} onChange={(e) => setForm({ ...form, problem: e.target.value })} />}
            </Field>
            <Field label="Cause">
              {(a) => <Textarea {...a} rows={2} value={form.cause} onChange={(e) => setForm({ ...form, cause: e.target.value })} />}
            </Field>
            <Field label="Fix" required help="Phrase it so a requester could apply it, if they can.">
              {(a) => <Textarea {...a} rows={3} value={form.fix} onChange={(e) => setForm({ ...form, fix: e.target.value })} />}
            </Field>
            <label className="flex items-start gap-2 text-sm text-slate-700">
              <input
                type="checkbox"
                checked={form.shareable}
                onChange={(e) => setForm({ ...form, shareable: e.target.checked })}
                className="mt-0.5 size-4 rounded text-brand-700 focus:ring-brand-600"
              />
              <span>
                Shareable with requesters
                <span className="block text-xs text-slate-500">
                  Untick to keep it for the DevOps team only (internal details, other teams' systems).
                </span>
              </span>
            </label>
            <div className="flex flex-wrap gap-2">
              <Button busy={busy === "approve"} onClick={() => void save(true)}>
                {data.status === "approved" ? "Save" : "Approve"}
              </Button>
              {data.status !== "approved" && (
                <Button variant="secondary" busy={busy === "save"} onClick={() => void save(false)}>
                  Save draft
                </Button>
              )}
              {data.assistant_configured && (
                <Button variant="ghost" busy={busy === "redraft"} onClick={() => void redraft()}>
                  <RefreshCw className="size-3.5" aria-hidden /> Draft again
                </Button>
              )}
            </div>
          </>
        )}
      </div>
    </Card>
    </section>
  );
}
