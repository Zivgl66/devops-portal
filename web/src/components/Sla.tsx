import { Timer } from "lucide-react";

import { CLOCK_TONE, clockText, liveState, useNow } from "../lib/sla";
import { formatDateTime } from "../lib/tickets";
import type { Clock, SlaBadge as SlaBadgeData, TicketDetail } from "../lib/types";
import { Badge, Card, CardHeader } from "./ui";

/** Compact countdown for lists: "Response · 12m left". */
export function SlaBadge({ sla }: { sla: SlaBadgeData | null }) {
  const now = useNow();
  if (!sla || sla.state === "stopped") return <span className="text-slate-300">—</span>;
  const state = liveState(sla, now);
  return (
    <Badge tone={CLOCK_TONE[state]} className="tabular-nums">
      <Timer className="size-3" aria-hidden />
      {sla.clock === "response" ? "Response" : "Fix"} · {clockText({ ...sla, state }, now)}
    </Badge>
  );
}

function ClockRow({ label, clock, now }: { label: string; clock: Clock | null; now: number }) {
  if (!clock) {
    return (
      <div className="flex items-center justify-between text-sm">
        <span className="text-slate-600">{label}</span>
        <span className="text-slate-400">No target</span>
      </div>
    );
  }
  const state = liveState(clock, now);
  return (
    <div>
      <div className="flex items-center justify-between gap-2 text-sm">
        <span className="text-slate-600">{label}</span>
        <Badge tone={CLOCK_TONE[state]} className="tabular-nums">
          {clockText({ ...clock, state }, now)}
        </Badge>
      </div>
      {clock.due_at && (
        <div className="mt-0.5 text-right text-xs text-slate-400">due {formatDateTime(clock.due_at)}</div>
      )}
    </div>
  );
}

/** The ticket page's SLA card: both clocks with live countdowns. */
export function SlaCard({ ticket }: { ticket: TicketDetail }) {
  const now = useNow(15_000);
  const { response, resolution, paused } = ticket.sla_detail;
  if (!response && !resolution) return null;
  return (
    <Card>
      <CardHeader
        title={
          <span className="flex items-center gap-2">
            <Timer className="size-4 text-slate-500" aria-hidden /> SLA
          </span>
        }
        actions={paused && <Badge>Paused: waiting on requester</Badge>}
      />
      <div className="space-y-3 p-4" data-testid="sla-card">
        <ClockRow label="First response" clock={response} now={now} />
        <ClockRow label="Resolution" clock={resolution} now={now} />
      </div>
    </Card>
  );
}
