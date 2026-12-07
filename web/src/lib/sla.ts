import { useEffect, useState } from "react";

import type { Tone } from "./tickets";
import type { Clock, ClockState } from "./types";

/** "45m", "2h 10m", "3d 4h": the two largest units. */
export function formatDuration(ms: number): string {
  const minutes = Math.max(0, Math.round(Math.abs(ms) / 60_000));
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor((minutes % 1440) / 60);
  const mins = minutes % 60;
  if (days > 0) return hours ? `${days}d ${hours}h` : `${days}d`;
  if (hours > 0) return mins ? `${hours}h ${mins}m` : `${hours}h`;
  return `${mins}m`;
}

export const CLOCK_TONE: Record<ClockState, Tone> = {
  ok: "sky",
  warning: "amber",
  breached: "rose",
  paused: "slate",
  met: "emerald",
  missed: "rose",
  stopped: "slate",
};

/** What a clock says right now, e.g. "2h 10m left", "Overdue 35m", "Paused". */
export function clockText(clock: Clock, now: number): string {
  const due = clock.due_at ? new Date(clock.due_at).getTime() : null;
  switch (clock.state) {
    case "ok":
    case "warning":
      // the server's state may be a little stale; trust the clock for the wording
      if (due !== null && due <= now) return `Overdue ${formatDuration(now - due)}`;
      return due === null ? "Running" : `${formatDuration(due - now)} left`;
    case "breached":
      return due === null ? "Overdue" : `Overdue ${formatDuration(now - due)}`;
    case "paused":
      return "Paused";
    case "met":
      return "Met";
    case "missed":
      return "Missed";
    case "stopped":
      return "Stopped";
  }
}

/** Live state: a running clock can cross into warning/breach between server refreshes. */
export function liveState(clock: Clock, now: number): ClockState {
  if (clock.state !== "ok" && clock.state !== "warning") return clock.state;
  const due = clock.due_at ? new Date(clock.due_at).getTime() : null;
  const warn = clock.warn_at ? new Date(clock.warn_at).getTime() : null;
  if (due !== null && now >= due) return "breached";
  if (warn !== null && now >= warn) return "warning";
  return clock.state;
}

/** Re-renders every `intervalMs` so countdowns stay current. */
export function useNow(intervalMs = 30_000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(id);
  }, [intervalMs]);
  return now;
}
