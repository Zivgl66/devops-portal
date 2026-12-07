import { formatDuration } from "./sla";

/** Filters for /api/dashboard/*. Dates are UTC days (YYYY-MM-DD), both inclusive. */
export interface DashboardFilters {
  from: string;
  to: string;
  type: string;
  team: string;
  service: string;
  priority: string;
  assignee: string; // a user id, "none" for unassigned, or "" for anyone
}

export const RANGE_PRESETS = [
  { days: 7, label: "Last 7 days" },
  { days: 30, label: "Last 30 days" },
  { days: 90, label: "Last 90 days" },
  { days: 365, label: "Last 12 months" },
] as const;

export const DEFAULT_DAYS = 30;
const FILTER_KEYS = ["type", "team", "service", "priority", "assignee"] as const;

export function isoDay(date: Date): string {
  return date.toISOString().slice(0, 10);
}

/** The last `days` days up to and including today (UTC). */
export function rangeFor(days: number, today: Date): { from: string; to: string } {
  const start = new Date(today.getTime() - (days - 1) * 86_400_000);
  return { from: isoDay(start), to: isoDay(today) };
}

/** Which preset the range matches, or "custom". */
export function presetOf(filters: Pick<DashboardFilters, "from" | "to">, today: Date): string {
  const match = RANGE_PRESETS.find((p) => {
    const r = rangeFor(p.days, today);
    return r.from === filters.from && r.to === filters.to;
  });
  return match ? String(match.days) : "custom";
}

const DAY = /^\d{4}-\d{2}-\d{2}$/;

/** Read the filters from the page URL, falling back to the last 30 days. */
export function filtersFromParams(params: URLSearchParams, today: Date): DashboardFilters {
  const fallback = rangeFor(DEFAULT_DAYS, today);
  let from = params.get("from") ?? "";
  let to = params.get("to") ?? "";
  if (!DAY.test(from) || !DAY.test(to) || from > to) ({ from, to } = fallback);
  const out: DashboardFilters = { from, to, type: "", team: "", service: "", priority: "", assignee: "" };
  for (const key of FILTER_KEYS) out[key] = params.get(key) ?? "";
  return out;
}

/** Query string for the API (and the page URL): empty filters are left out. */
export function toParams(filters: DashboardFilters): URLSearchParams {
  const params = new URLSearchParams({ from: filters.from, to: filters.to });
  for (const key of FILTER_KEYS) if (filters[key]) params.set(key, filters[key]);
  return params;
}

export function activeFilterCount(filters: DashboardFilters): number {
  return FILTER_KEYS.filter((key) => filters[key]).length;
}

/** "—" for no data, "<1m" for tiny values, else the two largest units ("3h 20m"). */
export function durationText(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "—";
  if (seconds < 60) return "<1m";
  return formatDuration(seconds * 1000);
}

export function hoursOf(seconds: number): number {
  return Math.round((seconds / 3600) * 10) / 10;
}

export function percentText(rate: number | null | undefined): string {
  if (rate === null || rate === undefined) return "—";
  const pct = rate * 100;
  return `${pct === Math.round(pct) ? pct.toFixed(0) : pct.toFixed(1)}%`;
}

/** Axis label for a bucket start: "Nov 3" (days) or "Nov 3" week of (weeks). */
export function bucketLabel(day: string): string {
  const date = new Date(`${day}T00:00:00Z`);
  return date.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
}

/** A bucket the date range only partly covers (weeks cut at either end; today so far). */
export function isPartialBucket(
  bucket: string,
  size: "day" | "week",
  filters: Pick<DashboardFilters, "from" | "to">,
  today: Date = new Date(),
): boolean {
  const start = Date.parse(`${bucket}T00:00:00Z`);
  const end = start + (size === "week" ? 7 : 1) * 86_400_000; // exclusive
  const from = Date.parse(`${filters.from}T00:00:00Z`);
  const to = Date.parse(`${filters.to}T00:00:00Z`) + 86_400_000;
  return start < from || end > Math.min(to, today.getTime());
}

export function csvFileName(name: string, filters: Pick<DashboardFilters, "from" | "to">): string {
  return `dashboard-${name}-${filters.from}-to-${filters.to}.csv`;
}

// --- API shapes (api/app/services/metrics.py) ---------------------------------------------

export interface Count {
  key: string;
  label: string;
  count: number;
}

export interface Section<T> {
  start: string;
  end: string;
  data: T;
}

export interface Volume {
  bucket: "day" | "week";
  opened: number;
  done: number;
  open_now: number;
  series: { bucket: string; opened: number; done: number }[];
  by_status: Count[];
  by_type: Count[];
  by_team: Count[];
  by_service: Count[];
  by_priority: Count[];
}

export interface Why {
  categories: Count[];
  top_services: { service: string; opened: number }[];
  top_problems: { service: string; category: string; count: number }[];
  root_causes: {
    key: string;
    title: string;
    service: string | null;
    category: string | null;
    root_cause: string | null;
    resolved_at: string;
  }[];
  reopen: { done: number; reopened: number; rate: number | null };
}

export interface Durations {
  key: string;
  count: number;
  avg_seconds: number | null;
  median_seconds: number | null;
  p90_seconds: number | null;
}

export interface SlaRow {
  priority: string;
  response_met: number;
  response_missed: number;
  response_pending: number;
  response_rate: number | null;
  resolution_met: number;
  resolution_missed: number;
  resolution_pending: number;
  resolution_rate: number | null;
}

export interface Speed {
  mtta: Durations[];
  mttr: Durations[];
  sla: SlaRow[];
  aging: Count[];
  oldest: {
    key: string;
    title: string;
    status: string;
    priority: string;
    assignee: string | null;
    created_at: string;
    age_seconds: number;
  }[];
  time_in_status: {
    status: string;
    label: string;
    tickets: number;
    avg_seconds: number;
    total_seconds: number;
  }[];
}

export interface LoadRow {
  assignee_id: string | null;
  assignee: string;
  P1: number;
  P2: number;
  P3: number;
  P4: number;
  total: number;
}

export interface People {
  load: LoadRow[];
  closed_by: { user_id: string | null; name: string; count: number }[];
  working_on: {
    assignee: string;
    key: string;
    title: string;
    status: string;
    priority: string;
    since: string;
  }[];
}

export interface Option {
  value: string;
  label: string;
}

export interface DashboardOptions {
  types: Option[];
  teams: Option[];
  services: Option[];
  assignees: Option[];
}

export interface Ai {
  suggestions_shown: number;
  deflections: number;
  escalated: number;
  deflection_rate: number | null;
  chats: number;
  chat_questions: number;
  rated_up: number;
  rated_down: number;
  helpful_rate: number | null;
  kb_approved: number;
  kb_waiting_review: number;
  usage: { feature: string; calls: number; input_tokens: number; output_tokens: number }[];
  top_fixes: { title: string; count: number }[];
}
