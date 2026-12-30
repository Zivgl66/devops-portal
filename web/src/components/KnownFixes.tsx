import { useQuery } from "@tanstack/react-query";
import { CircleCheck, Lightbulb } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router";

import { useApi } from "../auth/useMe";
import { jsonBody } from "../lib/api";
import { worthLookingUp, type KnownFix, type SuggestResult } from "../lib/assistant";
import { RichText } from "./RichText";
import { Button, Card } from "./ui";

export function useAssistantStatus() {
  const api = useApi();
  return useQuery({
    queryKey: ["assistant", "status"],
    queryFn: () => api<{ chat: boolean; suggestions: boolean }>("/api/assistant/status"),
    staleTime: 60_000,
  });
}

/** Looks up known fixes while the title and description are typed (debounced). */
export function useKnownFixes(title: string, description: string, type: string, enabled: boolean) {
  const api = useApi();
  const [query, setQuery] = useState<{ title: string; description: string } | null>(null);

  useEffect(() => {
    if (!enabled || !worthLookingUp(title, description)) return;
    const handle = setTimeout(() => setQuery({ title, description }), 700);
    return () => clearTimeout(handle);
  }, [title, description, enabled]);

  return useQuery({
    queryKey: ["assistant", "suggest", type, query],
    queryFn: () =>
      api<SuggestResult>("/api/assistant/suggest", jsonBody({ ...query, type })),
    enabled: enabled && query !== null,
    staleTime: Infinity,
    retry: false,
  });
}

export type FixDecision = { kind: "solved"; fix: KnownFix } | { kind: "escalated" } | null;

/** "This looks like a known issue": the fixes, "This solved it" and "I still need help". */
export function KnownFixesPanel({
  result,
  decision,
  onDecide,
}: {
  result: SuggestResult;
  decision: FixDecision;
  onDecide: (d: FixDecision) => void;
}) {
  const api = useApi();
  const [busy, setBusy] = useState(false);

  async function decide(next: Exclude<FixDecision, null>) {
    if (result.suggestion_id === null) return;
    setBusy(true);
    try {
      await api(
        `/api/assistant/suggestions/${result.suggestion_id}/outcome`,
        jsonBody(
          next.kind === "solved"
            ? { outcome: "solved", entry_id: next.fix.id }
            : { outcome: "escalated" },
        ),
      );
      onDecide(next);
    } finally {
      setBusy(false);
    }
  }

  if (decision?.kind === "solved") {
    return (
      <Card className="p-5" >
        <div className="flex items-start gap-3" data-testid="deflected">
          <CircleCheck className="mt-0.5 size-5 text-emerald-600" aria-hidden />
          <div>
            <h2 className="text-sm font-semibold text-slate-900">Glad that helped</h2>
            <p className="mt-1 text-sm text-slate-600">
              No ticket was opened. If the problem comes back, start a new request.
            </p>
            <Link to="/" className="mt-3 inline-block text-sm font-medium text-brand-700 hover:underline">
              Back to home
            </Link>
          </div>
        </div>
      </Card>
    );
  }
  if (decision?.kind === "escalated" || result.items.length === 0) return null;

  return (
    <Card className="overflow-hidden ring-amber-200">
      <section aria-label="Known fixes" data-testid="known-fixes">
        <div className="flex items-start gap-3 bg-amber-50 px-5 py-3">
          <Lightbulb className="mt-0.5 size-5 shrink-0 text-amber-600" aria-hidden />
          <div>
            <h2 className="text-sm font-semibold text-slate-900">This looks like a known issue</h2>
            <p className="text-xs text-slate-600">
              The DevOps team fixed something similar before. Try this first:
            </p>
          </div>
        </div>
        <ul className="divide-y divide-slate-100">
          {result.items.map((fix) => (
            <li key={fix.id} className="px-5 py-4">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h3 className="text-sm font-medium text-slate-900">{fix.title}</h3>
                {fix.ticket_key && (
                  <Link to={`/tickets/${fix.ticket_key}`} className="text-xs text-brand-700 hover:underline">
                    {fix.ticket_key}
                  </Link>
                )}
              </div>
              {fix.cause && <p className="mt-1 text-sm text-slate-600">{fix.cause}</p>}
              {!fix.ticket_key && !fix.cause && fix.problem && (
                <p className="mt-1 text-sm text-slate-600">{fix.problem}</p>
              )}
              {fix.fix && (
                <div className="mt-2 rounded-lg bg-slate-50 px-3 py-2 text-sm text-slate-800">
                  <p className="font-medium">What fixed it</p>
                  <RichText text={fix.fix} className="mt-1" />
                </div>
              )}
              <Button
                size="sm"
                variant="secondary"
                className="mt-3"
                busy={busy}
                onClick={() => void decide({ kind: "solved", fix })}
              >
                <CircleCheck className="size-3.5" aria-hidden /> This solved it
              </Button>
            </li>
          ))}
        </ul>
        <div className="flex items-center justify-between gap-3 border-t border-slate-100 bg-slate-50 px-5 py-3">
          <p className="text-xs text-slate-500">Not it? Send the request; the team sees what you tried.</p>
          <Button size="sm" variant="ghost" busy={busy} onClick={() => void decide({ kind: "escalated" })}>
            I still need help
          </Button>
        </div>
      </section>
    </Card>
  );
}
