import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Download, FilterX } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { useAuth } from "../auth/AuthContext";
import { useApi } from "../auth/useMe";
import {
  Button,
  Card,
  CardHeader,
  ErrorBanner,
  Input,
  PageHeader,
  PriorityBadge,
  Select,
  StatusBadge,
  Tabs,
} from "../components/ui";
import { apiBlob } from "../lib/api";
import { cn } from "../lib/cn";
import {
  RANGE_PRESETS,
  activeFilterCount,
  bucketLabel,
  csvFileName,
  durationText,
  filtersFromParams,
  hoursOf,
  isPartialBucket,
  percentText,
  presetOf,
  rangeFor,
  toParams,
  type Ai,
  type Count,
  type DashboardFilters,
  type DashboardOptions,
  type Durations,
  type People,
  type Section,
  type Speed,
  type Volume,
  type Why,
} from "../lib/dashboard";
import { PRIORITY_META } from "../lib/tickets";
import type { Priority, Status } from "../lib/types";

// Chart colors are CSS variables (src/styles.css) so they follow the theme. Validated with the
// dataviz palette checks for both surfaces: two categorical series, a single-series brand color,
// and a one-hue ramp for priority (P1 most prominent).
const SERIES_1 = "var(--chart-1)";
const SERIES_2 = "var(--chart-2)";
const SINGLE = "var(--chart-single)";
const PRIORITY_RAMP: Record<Priority, string> = {
  P1: "var(--chart-p1)",
  P2: "var(--chart-p2)",
  P3: "var(--chart-p3)",
  P4: "var(--chart-p4)",
};
const GRID = "var(--chart-grid)";
const AXIS = { fontSize: 12, fill: "var(--chart-axis)" };
// legend text stays in ink; the swatch next to it carries the series color
const legendText = (value: string) => <span style={{ color: "var(--chart-legend)" }}>{value}</span>;

type SectionName = "volume" | "why" | "speed" | "people" | "ai";

function useSection<T>(name: SectionName, filters: DashboardFilters) {
  const api = useApi();
  const qs = toParams(filters).toString();
  return useQuery({
    queryKey: ["dashboard", name, qs],
    queryFn: () => api<Section<T>>(`/api/dashboard/${name}?${qs}`),
    placeholderData: keepPreviousData,
    staleTime: 60_000,
  });
}

export function DashboardPage() {
  const [params, setParams] = useSearchParams();
  const today = new Date();
  const filters = filtersFromParams(params, today);
  // Merge into the URL as it is now, not this render's copy (nor react-router's, which is the
  // same): a second change made before React re-renders must not undo the first.
  const setFilters = (changes: Partial<DashboardFilters>) => {
    const latest = filtersFromParams(new URLSearchParams(window.location.search), new Date());
    setParams(toParams({ ...latest, ...changes }), { replace: true });
  };

  const volume = useSection<Volume>("volume", filters);
  const why = useSection<Why>("why", filters);
  const speed = useSection<Speed>("speed", filters);
  const people = useSection<People>("people", filters);
  const ai = useSection<Ai>("ai", filters);
  const error = [volume, why, speed, people, ai].find((q) => q.isError)?.error;

  return (
    <>
      <PageHeader
        title="Dashboard"
        subtitle="Ticket volume, reasons, speed and workload across the DevOps team."
        actions={<CsvButton name="tickets" filters={filters} label="Export tickets" />}
      />
      <FilterBar filters={filters} onChange={setFilters} today={today} />
      {error && (
        <div className="mb-4">
          <ErrorBanner>{error.message}</ErrorBanner>
        </div>
      )}
      <Kpis volume={volume.data?.data} why={why.data?.data} speed={speed.data?.data} />

      <SectionTitle>Volume</SectionTitle>
      <div className="grid gap-4 lg:grid-cols-3">
        <ChartCard
          className="lg:col-span-2"
          title="Opened vs done"
          hint="Done = resolved, rejected, marked duplicate or withdrawn by the requester. Weeks cut by the range edges are partial."
          exportName="volume"
          filters={filters}
          testId="chart-volume"
        >
          {volume.data ? <VolumeChart data={volume.data.data} filters={filters} /> : <Loading />}
        </ChartCard>
        <BacklogCard data={volume.data?.data} filters={filters} />
      </div>

      <SectionTitle>Why</SectionTitle>
      <div className="grid gap-4 lg:grid-cols-3">
        <ChartCard
          title="Resolution categories"
          hint="Tickets resolved in the range."
          exportName="categories"
          filters={filters}
          testId="chart-categories"
        >
          {why.data ? <HBars rows={why.data.data.categories} unit="tickets" /> : <Loading />}
        </ChartCard>
        <ChartCard
          title="Top problems"
          hint="Service and resolution category of tickets resolved in the range."
          exportName="top-problems"
          filters={filters}
        >
          {why.data ? (
            <SimpleTable
              empty="Nothing resolved in this range."
              head={["Service", "Category", "Tickets"]}
              rows={why.data.data.top_problems.map((r) => [r.service, r.category, r.count])}
            />
          ) : (
            <Loading />
          )}
        </ChartCard>
        <ChartCard
          title="Busiest services"
          hint="Tickets opened in the range."
          exportName="top-services"
          filters={filters}
          testId="chart-services"
        >
          {why.data ? (
            <HBars
              rows={why.data.data.top_services.map((r) => ({
                key: r.service,
                label: r.service,
                count: r.opened,
              }))}
              unit="tickets"
            />
          ) : (
            <Loading />
          )}
        </ChartCard>
      </div>
      <ChartCard
        className="mt-4"
        title="Recent root causes"
        exportName="root-causes"
        filters={filters}
      >
        {why.data ? (
          <SimpleTable
            empty="Nothing resolved in this range."
            head={["Ticket", "Service", "Category", "Root cause"]}
            rows={why.data.data.root_causes.map((r) => [
              <TicketLink key={r.key} ticketKey={r.key} title={r.title} />,
              r.service ?? "—",
              r.category ?? "—",
              <span key="c" className="text-slate-600">
                {r.root_cause}
              </span>,
            ])}
          />
        ) : (
          <Loading />
        )}
      </ChartCard>

      <SectionTitle>Speed</SectionTitle>
      <div className="grid gap-4 lg:grid-cols-2">
        <ChartCard
          title="SLA compliance by priority"
          hint="Tickets opened in the range: met / (met + missed). Pending clocks aren't counted."
          exportName="sla"
          filters={filters}
          testId="chart-sla"
        >
          {speed.data ? <SlaChart data={speed.data.data} /> : <Loading />}
        </ChartCard>
        <ChartCard
          title="Time to first response and to resolve"
          hint="MTTA: tickets opened in the range. MTTR: tickets resolved in the range."
          exportName="mttr"
          filters={filters}
        >
          {speed.data ? <DurationTable data={speed.data.data} /> : <Loading />}
        </ChartCard>
        <ChartCard
          title="Average time in each status"
          hint="Tickets opened in the range; a status a ticket is still in counts up to now."
          exportName="time-in-status"
          filters={filters}
          testId="chart-status-time"
        >
          {speed.data ? (
            <HBars
              rows={speed.data.data.time_in_status.map((r) => ({
                key: r.status,
                label: r.label,
                count: hoursOf(r.avg_seconds),
              }))}
              unit="hours"
            />
          ) : (
            <Loading />
          )}
        </ChartCard>
        <ChartCard
          title="Open tickets by age"
          hint="Right now."
          exportName="aging"
          filters={filters}
          testId="chart-aging"
        >
          {speed.data ? (
            <VBars rows={speed.data.data.aging} unit="tickets" />
          ) : (
            <Loading />
          )}
        </ChartCard>
      </div>
      <ChartCard className="mt-4" title="Oldest open tickets" exportName="oldest" filters={filters}>
        {speed.data ? (
          <SimpleTable
            empty="No open tickets."
            head={["Ticket", "Status", "Priority", "Assignee", "Age"]}
            rows={speed.data.data.oldest.map((t) => [
              <TicketLink key={t.key} ticketKey={t.key} title={t.title} />,
              <StatusBadge key="s" status={t.status as Status} />,
              <PriorityBadge key="p" priority={t.priority as Priority} />,
              t.assignee ?? "Unassigned",
              durationText(t.age_seconds),
            ])}
          />
        ) : (
          <Loading />
        )}
      </ChartCard>

      <SectionTitle>People</SectionTitle>
      <div className="grid gap-4 lg:grid-cols-2">
        <ChartCard
          title="Open load per assignee"
          hint="Right now, by priority."
          exportName="load"
          filters={filters}
          testId="chart-load"
        >
          {people.data ? <LoadChart data={people.data.data} /> : <Loading />}
        </ChartCard>
        <ChartCard
          title="Tickets closed per person"
          hint="Who resolved, rejected or marked tickets duplicate in the range."
          exportName="closed-by"
          filters={filters}
          testId="chart-closed-by"
        >
          {people.data ? (
            <HBars
              rows={people.data.data.closed_by.map((r) => ({
                key: r.user_id ?? r.name,
                label: r.name,
                count: r.count,
              }))}
              unit="tickets"
            />
          ) : (
            <Loading />
          )}
        </ChartCard>
      </div>
      <ChartCard
        className="mt-4"
        title="Working on now"
        hint="Tickets in progress or waiting on the requester, by assignee."
        exportName="working-on"
        filters={filters}
      >
        {people.data ? (
          <SimpleTable
            empty="Nobody has a ticket in progress."
            head={["Assignee", "Ticket", "Status", "Priority", "Since"]}
            rows={people.data.data.working_on.map((w) => [
              w.assignee,
              <TicketLink key={w.key} ticketKey={w.key} title={w.title} />,
              <StatusBadge key="s" status={w.status as Status} />,
              <PriorityBadge key="p" priority={w.priority as Priority} />,
              durationText((Date.now() - Date.parse(w.since)) / 1000) + " ago",
            ])}
          />
        ) : (
          <Loading />
        )}
      </ChartCard>
      <AiSection data={ai.data?.data} filters={filters} />
    </>
  );
}

// --- AI assistant ------------------------------------------------------------------------------

const FEATURE_LABEL: Record<string, string> = {
  chat: "Chat answers",
  suggest: "Request-form lookups",
  kb_draft: "Summary drafts",
  ticket_draft: "Chat to ticket drafts",
  embed: "Embeddings",
};

function AiSection({ data, filters }: { data?: Ai; filters: DashboardFilters }) {
  const tiles = data
    ? [
        { label: "Known fixes shown", value: String(data.suggestions_shown), hint: "request-form lookups with a match" },
        { label: "Deflections", value: String(data.deflections), hint: `"This solved it", no ticket filed` },
        { label: "Deflection rate", value: percentText(data.deflection_rate), hint: `${data.escalated} still needed help` },
        { label: "Chat questions", value: String(data.chat_questions), hint: `${data.chats} conversations` },
        { label: "Answers rated helpful", value: percentText(data.helpful_rate), hint: `${data.rated_up} up · ${data.rated_down} down` },
        { label: "Knowledge base", value: String(data.kb_approved), hint: `approved · ${data.kb_waiting_review} drafts to review` },
      ]
    : [];
  return (
    <>
      <SectionTitle>AI assistant</SectionTitle>
      {!data ? (
        <Loading />
      ) : (
        <>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-6" data-testid="ai-kpis">
            {tiles.map((t) => (
              <Card key={t.label} className="px-4 py-3">
                <div className="text-xs font-medium text-slate-500">{t.label}</div>
                <div className="mt-1 text-2xl font-semibold tracking-tight text-slate-900 tabular-nums">{t.value}</div>
                <div className="mt-0.5 text-xs leading-snug text-slate-500">{t.hint}</div>
              </Card>
            ))}
          </div>
          <div className="mt-4 grid gap-4 lg:grid-cols-2">
            <ChartCard title="Fixes that solved it" hint="Known fixes people said solved their problem." exportName="ai-top-fixes" filters={filters}>
              <SimpleTable
                empty="No deflections in this range yet."
                head={["Known fix", "Times it solved it"]}
                rows={data.top_fixes.map((f) => [f.title, f.count])}
              />
            </ChartCard>
            <ChartCard title="LLM usage" hint="Calls and tokens per feature, for cost tracking." exportName="ai-usage" filters={filters}>
              <SimpleTable
                empty="No calls in this range."
                head={["Feature", "Calls", "Input tokens", "Output tokens"]}
                rows={data.usage.map((u) => [
                  FEATURE_LABEL[u.feature] ?? u.feature,
                  u.calls,
                  u.input_tokens.toLocaleString(),
                  u.output_tokens.toLocaleString(),
                ])}
              />
            </ChartCard>
          </div>
        </>
      )}
    </>
  );
}

// --- filters ---------------------------------------------------------------------------------

function FilterBar({
  filters,
  onChange,
  today,
}: {
  filters: DashboardFilters;
  onChange: (changes: Partial<DashboardFilters>) => void;
  today: Date;
}) {
  const api = useApi();
  const options = useQuery({
    queryKey: ["dashboard", "options"],
    queryFn: () => api<DashboardOptions>("/api/dashboard/options"),
    staleTime: 5 * 60_000,
  }).data;
  const preset = presetOf(filters, today);
  const set = onChange;

  const pick = (
    key: "type" | "team" | "service" | "assignee",
    label: string,
    all: string,
    items: { value: string; label: string }[] = [],
    extra?: ReactNode,
  ) => (
    <Select
      value={filters[key]}
      onChange={(e) => set({ [key]: e.target.value })}
      className="w-auto"
      aria-label={label}
    >
      <option value="">{all}</option>
      {extra}
      {items.map((o) => (
        <option key={o.value} value={o.value}>
          {o.label}
        </option>
      ))}
    </Select>
  );

  return (
    <div className="mb-6 flex flex-wrap items-center gap-2" data-testid="dashboard-filters">
      <Select
        value={preset}
        onChange={(e) => {
          if (e.target.value !== "custom") set(rangeFor(Number(e.target.value), today));
        }}
        className="w-auto"
        aria-label="Date range"
      >
        {RANGE_PRESETS.map((p) => (
          <option key={p.days} value={p.days}>
            {p.label}
          </option>
        ))}
        <option value="custom">Custom range</option>
      </Select>
      <Input
        type="date"
        value={filters.from}
        max={filters.to}
        onChange={(e) => e.target.value && set({ from: e.target.value })}
        className="w-auto"
        aria-label="From"
      />
      <span className="text-sm text-slate-500">to</span>
      <Input
        type="date"
        value={filters.to}
        min={filters.from}
        onChange={(e) => e.target.value && set({ to: e.target.value })}
        className="w-auto"
        aria-label="To"
      />
      {pick("type", "Type", "All types", options?.types)}
      {pick("team", "Team", "All teams", options?.teams)}
      {pick("service", "Service", "All services", options?.services)}
      <Select
        value={filters.priority}
        onChange={(e) => set({ priority: e.target.value })}
        className="w-auto"
        aria-label="Priority"
      >
        <option value="">Any priority</option>
        {(Object.keys(PRIORITY_META) as Priority[]).map((p) => (
          <option key={p} value={p}>
            {p} · {PRIORITY_META[p].label}
          </option>
        ))}
      </Select>
      {pick(
        "assignee",
        "Assignee",
        "Anyone",
        options?.assignees,
        <option value="none">Unassigned</option>,
      )}
      {activeFilterCount(filters) > 0 && (
        <Button
          variant="ghost"
          size="sm"
          onClick={() =>
            onChange({ type: "", team: "", service: "", priority: "", assignee: "" })
          }
        >
          <FilterX className="size-3.5" aria-hidden /> Clear filters
        </Button>
      )}
    </div>
  );
}

// --- building blocks ---------------------------------------------------------------------------

function SectionTitle({ children }: { children: ReactNode }) {
  return (
    <h2 className="mt-8 mb-3 text-sm font-semibold tracking-wide text-slate-500 uppercase">
      {children}
    </h2>
  );
}

/** A chart-sized placeholder: the card keeps its height, so nothing jumps when data arrives. */
function Loading() {
  return (
    <div className="space-y-3 p-4" role="status" aria-label="Loading">
      <div className="skeleton h-4 w-1/3" />
      <div className="skeleton h-44 w-full" />
    </div>
  );
}

function CsvButton({
  name,
  filters,
  label = "CSV",
}: {
  name: string;
  filters: DashboardFilters;
  label?: string;
}) {
  const { getToken } = useAuth();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  async function download() {
    setBusy(true);
    setFailed(false);
    try {
      const blob = await apiBlob(getToken, `/api/dashboard/export/${name}.csv?${toParams(filters)}`);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = csvFileName(name, filters);
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 10_000);
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Button
      variant={label === "CSV" ? "ghost" : "secondary"}
      size="sm"
      busy={busy}
      onClick={() => void download()}
      title={failed ? "Download failed. Try again." : `Download ${name} as CSV`}
      aria-label={label === "CSV" ? `Download ${name} as CSV` : undefined}
      className={cn(failed && "text-rose-700")}
    >
      {!busy && <Download className="size-3.5" aria-hidden />}
      {label}
    </Button>
  );
}

function ChartCard({
  title,
  hint,
  exportName,
  filters,
  className,
  testId,
  children,
}: {
  title: string;
  hint?: string;
  exportName: string;
  filters: DashboardFilters;
  className?: string;
  testId?: string;
  children: ReactNode;
}) {
  return (
    <Card className={cn("flex min-w-0 flex-col", className)}>
      <CardHeader title={title} actions={<CsvButton name={exportName} filters={filters} />} />
      {hint && <p className="px-5 pt-3 text-xs text-slate-500">{hint}</p>}
      <div className="min-w-0 flex-1 p-3" data-testid={testId}>
        {children}
      </div>
    </Card>
  );
}

function Kpis({ volume, why, speed }: { volume?: Volume; why?: Why; speed?: Speed }) {
  const sla = speed?.sla[0];
  const tiles: { label: string; value: string; hint: string }[] = [
    { label: "Opened", value: volume ? String(volume.opened) : "…", hint: "in the range" },
    { label: "Done", value: volume ? String(volume.done) : "…", hint: "resolved or closed otherwise" },
    { label: "Open now", value: volume ? String(volume.open_now) : "…", hint: "current backlog" },
    {
      label: "Median first response",
      value: speed ? durationText(speed.mtta[0].median_seconds) : "…",
      hint: speed ? `MTTA · ${speed.mtta[0].count} tickets` : "MTTA",
    },
    {
      label: "Median time to resolve",
      value: speed ? durationText(speed.mttr[0].median_seconds) : "…",
      hint: speed ? `MTTR · ${speed.mttr[0].count} tickets` : "MTTR",
    },
    {
      label: "Response SLA met",
      value: sla ? percentText(sla.response_rate) : "…",
      hint: sla ? `${sla.response_met} met · ${sla.response_missed} missed` : "",
    },
    {
      label: "Resolution SLA met",
      value: sla ? percentText(sla.resolution_rate) : "…",
      hint: sla ? `${sla.resolution_met} met · ${sla.resolution_missed} missed` : "",
    },
    {
      label: "Reopen rate",
      value: why ? percentText(why.reopen.rate) : "…",
      hint: why ? `${why.reopen.reopened} of ${why.reopen.done} done` : "",
    },
  ];
  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 2xl:grid-cols-8" data-testid="kpis">
      {tiles.map((t) => (
        <Card key={t.label} className="px-4 py-3">
          <div className="text-xs font-medium text-slate-500">{t.label}</div>
          <div className="mt-1 text-2xl font-semibold tracking-tight text-slate-900 tabular-nums">
            {t.value}
          </div>
          <div className="mt-0.5 text-xs leading-snug text-slate-500">{t.hint}</div>
        </Card>
      ))}
    </div>
  );
}

function TicketLink({ ticketKey, title }: { ticketKey: string; title: string }) {
  return (
    <Link to={`/tickets/${ticketKey}`} className="group block min-w-0">
      <span className="font-medium text-brand-700 group-hover:underline">{ticketKey}</span>{" "}
      <span className="text-slate-700">{title}</span>
    </Link>
  );
}

function SimpleTable({
  head,
  rows,
  empty,
}: {
  head: string[];
  rows: ReactNode[][];
  empty: string;
}) {
  if (rows.length === 0) return <p className="px-2 py-6 text-center text-sm text-slate-500">{empty}</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead>
          <tr className="border-b border-slate-100 text-xs text-slate-500">
            {head.map((h) => (
              <th key={h} className="px-2 py-2 font-medium">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i} className="border-b border-slate-50 last:border-0">
              {row.map((cell, j) => (
                <td key={j} className="px-2 py-2 align-top">
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function NoData() {
  return <p className="px-2 py-10 text-center text-sm text-slate-500">No data for these filters.</p>;
}

/** Horizontal bars for a ranked list of labels (single series, so no legend). */
function HBars({ rows, unit }: { rows: Count[]; unit: string }) {
  if (rows.every((r) => r.count === 0)) return <NoData />;
  const height = Math.max(120, rows.length * 30 + 30);
  return (
    <ResponsiveContainer width="100%" height={height}>
      <BarChart data={rows} layout="vertical" margin={{ left: 8, right: 24, top: 4, bottom: 4 }}>
        <CartesianGrid horizontal={false} stroke={GRID} />
        <XAxis type="number" allowDecimals={unit === "hours"} tick={AXIS} axisLine={false} tickLine={false} />
        <YAxis type="category" dataKey="label" width={140} tick={AXIS} axisLine={false} tickLine={false} />
        <Tooltip cursor={{ fill: "var(--chart-cursor)" }} formatter={(v) => [`${v} ${unit}`, ""]} separator="" />
        <Bar dataKey="count" fill={SINGLE} barSize={14} radius={[0, 4, 4, 0]} />
      </BarChart>
    </ResponsiveContainer>
  );
}

function VBars({ rows, unit }: { rows: Count[]; unit: string }) {
  if (rows.every((r) => r.count === 0)) return <NoData />;
  return (
    <ResponsiveContainer width="100%" height={220}>
      <BarChart data={rows} margin={{ left: -16, right: 8, top: 8, bottom: 0 }}>
        <CartesianGrid vertical={false} stroke={GRID} />
        <XAxis dataKey="label" tick={AXIS} axisLine={false} tickLine={false} />
        <YAxis allowDecimals={false} tick={AXIS} axisLine={false} tickLine={false} />
        <Tooltip cursor={{ fill: "var(--chart-cursor)" }} formatter={(v) => [`${v} ${unit}`, ""]} separator="" />
        <Bar dataKey="count" fill={SINGLE} barSize={28} radius={[4, 4, 0, 0]} />
      </BarChart>
    </ResponsiveContainer>
  );
}

function VolumeChart({ data, filters }: { data: Volume; filters: DashboardFilters }) {
  const rows = data.series.map((p) => ({
    ...p,
    label: bucketLabel(p.bucket),
    partial: isPartialBucket(p.bucket, data.bucket, filters),
  }));
  return (
    <ResponsiveContainer width="100%" height={260}>
      <LineChart data={rows} margin={{ left: -16, right: 12, top: 8, bottom: 0 }}>
        <CartesianGrid vertical={false} stroke={GRID} />
        <XAxis dataKey="label" tick={AXIS} axisLine={false} tickLine={false} minTickGap={16} />
        <YAxis allowDecimals={false} tick={AXIS} axisLine={false} tickLine={false} />
        <Tooltip
          labelFormatter={(label, payload) => {
            const partial = payload?.[0]?.payload?.partial ? " (partial)" : "";
            return data.bucket === "week" ? `Week of ${label}${partial}` : `${label}${partial}`;
          }}
        />
        <Legend iconType="plainline" wrapperStyle={{ fontSize: 12 }} formatter={legendText} />
        <Line
          type="monotone"
          dataKey="opened"
          name="Opened"
          stroke={SERIES_1}
          strokeWidth={2}
          dot={false}
          activeDot={{ r: 4 }}
        />
        <Line
          type="monotone"
          dataKey="done"
          name="Done"
          stroke={SERIES_2}
          strokeWidth={2}
          dot={false}
          activeDot={{ r: 4 }}
        />
      </LineChart>
    </ResponsiveContainer>
  );
}

type BacklogDim = "by_status" | "by_priority" | "by_type" | "by_team" | "by_service";
const BACKLOG_TABS: { value: BacklogDim; label: string; exportName: string }[] = [
  { value: "by_status", label: "Status", exportName: "backlog-status" },
  { value: "by_priority", label: "Priority", exportName: "backlog-priority" },
  { value: "by_type", label: "Type", exportName: "backlog-type" },
  { value: "by_team", label: "Team", exportName: "backlog-team" },
  { value: "by_service", label: "Service", exportName: "backlog-service" },
];

function BacklogCard({ data, filters }: { data?: Volume; filters: DashboardFilters }) {
  const [dim, setDim] = useState<BacklogDim>("by_status");
  const tab = BACKLOG_TABS.find((t) => t.value === dim)!;
  return (
    <ChartCard
      title={`Backlog now${data ? ` (${data.open_now})` : ""}`}
      hint="Open tickets right now; the date range doesn't apply."
      exportName={tab.exportName}
      filters={filters}
      testId="chart-backlog"
    >
      <div className="mb-2">
        <Tabs value={dim} onChange={setDim} tabs={BACKLOG_TABS} />
      </div>
      {data ? <HBars rows={data[dim]} unit="open" /> : <Loading />}
    </ChartCard>
  );
}

function SlaChart({ data }: { data: Speed }) {
  const rows = data.sla
    .filter((r) => r.priority !== "all")
    .map((r) => ({
      priority: r.priority,
      response: r.response_rate === null ? null : Math.round(r.response_rate * 1000) / 10,
      resolution: r.resolution_rate === null ? null : Math.round(r.resolution_rate * 1000) / 10,
      detail: r,
    }));
  if (rows.every((r) => r.response === null && r.resolution === null)) return <NoData />;
  return (
    <>
      <ResponsiveContainer width="100%" height={220}>
        <BarChart data={rows} margin={{ left: -16, right: 8, top: 8, bottom: 0 }} barGap={2}>
          <CartesianGrid vertical={false} stroke={GRID} />
          <XAxis dataKey="priority" tick={AXIS} axisLine={false} tickLine={false} />
          <YAxis domain={[0, 100]} unit="%" tick={AXIS} axisLine={false} tickLine={false} />
          <Tooltip
            cursor={{ fill: "var(--chart-cursor)" }}
            formatter={(v) => (v === null || v === undefined ? "—" : `${v}%`)}
          />
          <Legend wrapperStyle={{ fontSize: 12 }} formatter={legendText} />
          <Bar dataKey="response" name="First response" fill={SERIES_1} barSize={18} radius={[4, 4, 0, 0]} />
          <Bar dataKey="resolution" name="Resolution" fill={SERIES_2} barSize={18} radius={[4, 4, 0, 0]} />
        </BarChart>
      </ResponsiveContainer>
      <SimpleTable
        empty=""
        head={["Priority", "Response met / missed / pending", "Resolution met / missed / pending"]}
        rows={data.sla.map((r) => [
          r.priority === "all" ? "All" : r.priority,
          `${r.response_met} / ${r.response_missed} / ${r.response_pending}`,
          `${r.resolution_met} / ${r.resolution_missed} / ${r.resolution_pending}`,
        ])}
      />
    </>
  );
}

function DurationTable({ data }: { data: Speed }) {
  const label = (d: Durations) => (d.key === "all" ? "All" : d.key);
  const row = (name: string, d: Durations) => [
    name,
    label(d),
    durationText(d.median_seconds),
    durationText(d.avg_seconds),
    durationText(d.p90_seconds),
    d.count,
  ];
  return (
    <SimpleTable
      empty=""
      head={["", "Priority", "Median", "Average", "90th pct", "Tickets"]}
      rows={[
        ...data.mtta.map((d, i) => row(i === 0 ? "First response" : "", d)),
        ...data.mttr.map((d, i) => row(i === 0 ? "Resolve" : "", d)),
      ]}
    />
  );
}

function LoadChart({ data }: { data: People }) {
  if (data.load.length === 0) return <NoData />;
  const height = Math.max(140, data.load.length * 32 + 50);
  return (
    <ResponsiveContainer width="100%" height={height}>
      <BarChart
        data={data.load}
        layout="vertical"
        margin={{ left: 8, right: 24, top: 4, bottom: 4 }}
      >
        <CartesianGrid horizontal={false} stroke={GRID} />
        <XAxis type="number" allowDecimals={false} tick={AXIS} axisLine={false} tickLine={false} />
        <YAxis type="category" dataKey="assignee" width={140} tick={AXIS} axisLine={false} tickLine={false} />
        <Tooltip cursor={{ fill: "var(--chart-cursor)" }} />
        <Legend wrapperStyle={{ fontSize: 12 }} formatter={legendText} />
        {(["P1", "P2", "P3", "P4"] as Priority[]).map((p, i, all) => (
          <Bar
            key={p}
            dataKey={p}
            name={`${p} · ${PRIORITY_META[p].label}`}
            stackId="load"
            fill={PRIORITY_RAMP[p]}
            stroke="var(--chart-gap)"
            strokeWidth={1}
            barSize={16}
            radius={i === all.length - 1 ? [0, 4, 4, 0] : undefined}
          />
        ))}
      </BarChart>
    </ResponsiveContainer>
  );
}
