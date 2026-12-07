import { ChevronLeft, ChevronRight, Inbox, Search, SquarePlus } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";

import { useMe } from "../auth/useMe";
import { SlaBadge } from "../components/Sla";
import {
  Avatar,
  Button,
  Card,
  EmptyState,
  ErrorBanner,
  Input,
  PageHeader,
  PriorityBadge,
  Select,
  Spinner,
  StatusBadge,
  Tabs,
  TypeChip,
} from "../components/ui";
import { useTicketCounts, useTicketList, useTicketTypes } from "../lib/queries";
import { PRIORITY_META, STATUS_META, timeAgo } from "../lib/tickets";
import type { Priority, Status, TicketSummary } from "../lib/types";

type Mode = "mine" | "queue";

interface TabDef {
  value: string;
  label: string;
  scope: string;
  status?: string;
  count?: number;
}

export function MyTicketsPage() {
  return <TicketListPage mode="mine" />;
}

export function QueuePage() {
  return <TicketListPage mode="queue" />;
}

function TicketListPage({ mode }: { mode: Mode }) {
  const me = useMe();
  const counts = useTicketCounts().data;
  const types = useTicketTypes().data ?? [];
  const [params, setParams] = useSearchParams();

  const tabs: TabDef[] = useMemo(() => {
    if (mode === "queue") {
      return [
        { value: "unassigned", label: "Unassigned", scope: "unassigned", status: "open", count: counts?.unassigned_open },
        { value: "assigned", label: "Assigned to me", scope: "assigned", status: "open", count: counts?.assigned_open },
        { value: "open", label: "All open", scope: "all", status: "open" },
        { value: "all", label: "Everything", scope: "all" },
      ];
    }
    return [
      { value: "mine", label: "Opened by me", scope: "mine", count: counts?.mine_open },
      ...(me.team ? [{ value: "team", label: `Team ${me.team}`, scope: "team", count: counts?.team_open }] : []),
      { value: "watching", label: "Watching", scope: "watching", count: counts?.watching_open },
    ];
  }, [mode, counts, me.team]);

  const tab = tabs.find((t) => t.value === params.get("tab")) ?? tabs[0];
  const status = params.get("status") ?? tab.status ?? "";
  const [search, setSearch] = useState(params.get("q") ?? "");

  // debounce the search box into the URL
  useEffect(() => {
    const handle = setTimeout(() => {
      if ((params.get("q") ?? "") !== search) update({ q: search || null, page: null });
    }, 300);
    return () => clearTimeout(handle);
  });

  function update(changes: Record<string, string | null>) {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(changes)) {
      if (value === null || value === "") next.delete(key);
      else next.set(key, value);
    }
    setParams(next, { replace: true });
  }

  const apiParams = new URLSearchParams({ scope: tab.scope, sort: mode === "queue" ? "priority" : "updated" });
  if (status && status !== "any") apiParams.set("status", status);
  for (const key of ["type", "priority", "q", "page"]) {
    const value = params.get(key);
    if (value) apiParams.set(key, value);
  }
  const list = useTicketList(apiParams);
  const page = list.data?.page ?? 1;
  const pages = list.data ? Math.max(1, Math.ceil(list.data.total / list.data.page_size)) : 1;

  return (
    <>
      <PageHeader
        title={mode === "queue" ? "Queue" : "My tickets"}
        subtitle={
          mode === "queue"
            ? "Everything the DevOps team is handling, most urgent first."
            : "Requests you opened, your team's, and ones you follow."
        }
        actions={
          mode === "mine" && (
            <Link to="/requests/new">
              <Button>
                <SquarePlus className="size-4" aria-hidden /> New request
              </Button>
            </Link>
          )
        }
      />

      <Tabs
        value={tab.value}
        onChange={(value) => update({ tab: value, status: null, page: null })}
        tabs={tabs}
      />

      <div className="my-4 flex flex-wrap gap-2">
        <div className="relative min-w-[14rem] flex-1">
          <Search
            className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-slate-400"
            aria-hidden
          />
          <Input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search titles and descriptions, or type a ticket number"
            className="pl-9"
            aria-label="Search tickets"
          />
        </div>
        <Select
          value={status || "any"}
          onChange={(e) => update({ status: e.target.value, page: null })}
          className="w-auto"
          aria-label="Status"
        >
          <option value="any">Any status</option>
          <option value="open">Open</option>
          <option value="done">Done</option>
          {(Object.keys(STATUS_META) as Status[]).map((s) => (
            <option key={s} value={s}>
              {STATUS_META[s].label}
            </option>
          ))}
        </Select>
        <Select
          value={params.get("type") ?? ""}
          onChange={(e) => update({ type: e.target.value, page: null })}
          className="w-auto"
          aria-label="Type"
        >
          <option value="">All types</option>
          {types.map((t) => (
            <option key={t.key} value={t.key}>
              {t.name}
            </option>
          ))}
        </Select>
        <Select
          value={params.get("priority") ?? ""}
          onChange={(e) => update({ priority: e.target.value, page: null })}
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
      </div>

      {list.isError && <ErrorBanner>{list.error.message}</ErrorBanner>}
      <Card className="overflow-hidden">
        {list.isPending ? (
          <div className="p-6">
            <Spinner />
          </div>
        ) : list.data && list.data.items.length === 0 ? (
          <EmptyState icon={Inbox} title="No tickets here">
            {params.get("q") || params.get("type") || params.get("priority")
              ? "Nothing matches these filters."
              : mode === "queue"
                ? "Nothing waiting. Nice."
                : "When you open a request it shows up here."}
          </EmptyState>
        ) : (
          <TicketTable tickets={list.data?.items ?? []} mode={mode} />
        )}
      </Card>

      {list.data && list.data.total > list.data.page_size && (
        <div className="mt-4 flex items-center justify-between text-sm text-slate-600">
          <span>
            {list.data.total} tickets · page {page} of {pages}
          </span>
          <div className="flex gap-2">
            <Button variant="secondary" size="sm" disabled={page <= 1} onClick={() => update({ page: String(page - 1) })}>
              <ChevronLeft className="size-4" aria-hidden /> Previous
            </Button>
            <Button variant="secondary" size="sm" disabled={page >= pages} onClick={() => update({ page: String(page + 1) })}>
              Next <ChevronRight className="size-4" aria-hidden />
            </Button>
          </div>
        </div>
      )}
    </>
  );
}

export function TicketTable({ tickets, mode }: { tickets: TicketSummary[]; mode: Mode }) {
  const navigate = useNavigate();
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full text-sm">
        <thead className="bg-slate-50 text-left text-xs font-medium tracking-wide text-slate-500 uppercase">
          <tr>
            <th className="px-5 py-3">Ticket</th>
            <th className="px-3 py-3">Status</th>
            <th className="px-3 py-3">Priority</th>
            {mode === "queue" && <th className="px-3 py-3">SLA</th>}
            <th className="px-3 py-3">{mode === "queue" ? "Requester" : "Assignee"}</th>
            <th className="px-5 py-3 text-right">Updated</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {tickets.map((t) => {
            const person = mode === "queue" ? t.requester : t.assignee;
            return (
              <tr
                key={t.id}
                onClick={() => navigate(`/tickets/${t.key}`)}
                className="cursor-pointer transition-colors hover:bg-slate-50"
              >
                <td className="max-w-md px-5 py-3">
                  <Link
                    to={`/tickets/${t.key}`}
                    onClick={(e) => e.stopPropagation()}
                    className="font-medium text-slate-900 hover:text-brand-800"
                  >
                    {t.title}
                  </Link>
                  <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-slate-500">
                    <span className="font-mono">{t.key}</span>
                    <TypeChip type={t.type} />
                    {mode === "queue" && t.team && <span>· {t.team.name}</span>}
                  </div>
                </td>
                <td className="px-3 py-3">
                  <StatusBadge status={t.status} />
                </td>
                <td className="px-3 py-3">
                  <PriorityBadge priority={t.priority} />
                </td>
                {mode === "queue" && (
                  <td className="px-3 py-3 whitespace-nowrap">
                    <SlaBadge sla={t.sla} />
                  </td>
                )}
                <td className="px-3 py-3">
                  {person ? (
                    <span className="flex items-center gap-2 whitespace-nowrap text-slate-700">
                      <Avatar name={person.name} size="sm" />
                      {person.name}
                    </span>
                  ) : (
                    <span className="text-slate-400">{mode === "queue" ? "—" : "Not assigned yet"}</span>
                  )}
                </td>
                <td className="px-5 py-3 text-right whitespace-nowrap text-slate-500">
                  {timeAgo(t.updated_at)}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
