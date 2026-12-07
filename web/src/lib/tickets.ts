import {
  Boxes,
  Bug,
  CircleHelp,
  Cloud,
  Database,
  GitBranch,
  KeyRound,
  Lock,
  Rocket,
  Server,
  Shield,
  Sparkles,
  Ticket,
  TriangleAlert,
  type LucideIcon,
} from "lucide-react";

import type { FieldDef, FieldValues, Priority, Status } from "./types";

export type Tone = "slate" | "brand" | "violet" | "amber" | "sky" | "emerald" | "rose" | "orange";

export const STATUS_META: Record<Status, { label: string; tone: Tone }> = {
  // one mapping everywhere: new blue, triaged teal, in progress violet, waiting amber,
  // resolved green, closed/duplicate grey, rejected red
  new: { label: "New", tone: "sky" },
  triaged: { label: "Triaged", tone: "brand" },
  in_progress: { label: "In progress", tone: "violet" },
  waiting_on_user: { label: "Waiting on requester", tone: "amber" },
  resolved: { label: "Resolved", tone: "emerald" },
  closed: { label: "Closed", tone: "slate" },
  rejected: { label: "Rejected", tone: "rose" },
  duplicate: { label: "Duplicate", tone: "slate" },
};

export const OPEN_STATUSES: Status[] = ["new", "triaged", "in_progress", "waiting_on_user"];

export const PRIORITY_META: Record<Priority, { label: string; tone: Tone; hint: string }> = {
  P1: { label: "Critical", tone: "rose", hint: "Production is down or everyone is blocked" },
  P2: { label: "High", tone: "orange", hint: "A team is blocked or badly slowed down" },
  P3: { label: "Normal", tone: "sky", hint: "Needs doing, but there's a way to keep working" },
  P4: { label: "Low", tone: "slate", hint: "Whenever there's time" },
};

export const TONE_CLASSES: Record<Tone, string> = {
  slate: "bg-slate-100 text-slate-700 ring-slate-200",
  brand: "bg-brand-50 text-brand-800 ring-brand-200",
  violet: "bg-violet-50 text-violet-800 ring-violet-200",
  amber: "bg-amber-50 text-amber-800 ring-amber-200",
  sky: "bg-sky-50 text-sky-800 ring-sky-200",
  emerald: "bg-emerald-50 text-emerald-800 ring-emerald-200",
  rose: "bg-rose-50 text-rose-800 ring-rose-200",
  orange: "bg-orange-50 text-orange-800 ring-orange-200",
};

/** Ticket type colors as picked in the admin. "teal" is the brand color. */
export const TYPE_COLORS = ["rose", "amber", "sky", "teal", "violet", "slate", "emerald", "orange"];

export function typeTone(color: string): Tone {
  if (color === "teal") return "brand";
  return (TYPE_COLORS.includes(color) ? color : "slate") as Tone;
}

export const TYPE_ICONS: Record<string, LucideIcon> = {
  alert: TriangleAlert,
  bug: Bug,
  sparkles: Sparkles,
  boxes: Boxes,
  ticket: Ticket,
  shield: Shield,
  database: Database,
  key: KeyRound,
  cloud: Cloud,
  git: GitBranch,
  server: Server,
  help: CircleHelp,
  lock: Lock,
  rocket: Rocket,
};

export function typeIcon(key: string): LucideIcon {
  return TYPE_ICONS[key] ?? Ticket;
}

/** Mirrors the API's show_if rule: select equals, multiselect includes, checkbox equals. */
export function isVisible(field: FieldDef, values: FieldValues): boolean {
  if (!field.show_if) return true;
  const current = values[field.show_if.field];
  if (Array.isArray(current)) return current.includes(field.show_if.equals);
  return current === field.show_if.equals;
}

/** A stored field value as text for the ticket page. */
export function displayValue(field: FieldDef, value: unknown): string {
  if (value === undefined || value === null || value === "") return "";
  const label = (v: unknown) => field.options?.find((o) => o.value === v)?.label ?? String(v);
  switch (field.type) {
    case "multiselect":
      return Array.isArray(value) ? value.map(label).join(", ") : String(value);
    case "select":
      return label(value);
    case "checkbox":
      return value ? "Yes" : "No";
    case "date":
      return new Date(`${String(value)}T00:00:00`).toLocaleDateString(undefined, {
        dateStyle: "medium",
      });
    default:
      return String(value);
  }
}

const relative = new Intl.RelativeTimeFormat("en", { numeric: "auto" });

export function timeAgo(iso: string, now = Date.now()): string {
  const seconds = Math.round((new Date(iso).getTime() - now) / 1000);
  const steps: [Intl.RelativeTimeFormatUnit, number][] = [
    ["year", 31_536_000],
    ["month", 2_592_000],
    ["week", 604_800],
    ["day", 86_400],
    ["hour", 3_600],
    ["minute", 60],
  ];
  for (const [unit, size] of steps) {
    if (Math.abs(seconds) >= size) return relative.format(Math.round(seconds / size), unit);
  }
  return "just now";
}

export function formatDateTime(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
