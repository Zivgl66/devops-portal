import { ArrowRight, Inbox } from "lucide-react";
import { Link } from "react-router";

import { useMe } from "../auth/useMe";
import { Card, CardHeader, EmptyState, PageHeader, Spinner, TypeIcon } from "../components/ui";
import { useTicketCounts, useTicketList, useTicketTypes } from "../lib/queries";
import { atLeast } from "../lib/roles";
import { TicketTable } from "./TicketListPage";

export function HomePage() {
  const me = useMe();
  const firstName = me.name.split(" ")[0];
  const types = useTicketTypes();
  const counts = useTicketCounts().data;
  const recent = useTicketList(new URLSearchParams({ scope: "mine", page_size: "5" }));
  const team = atLeast(me.role, "contributor");

  return (
    <>
      <PageHeader
        title={`Welcome, ${firstName}`}
        subtitle={
          <>
            What do you need from the DevOps team?
            {me.team && <span className="text-slate-400"> · Team {me.team}</span>}
          </>
        }
      />

      {team && counts && (
        <div className="mb-8 grid gap-4 sm:grid-cols-2">
          <QueueStat to="/queue?tab=unassigned" label="Unassigned in the queue" value={counts.unassigned_open} />
          <QueueStat to="/queue?tab=assigned" label="Assigned to you" value={counts.assigned_open} />
        </div>
      )}

      {types.isPending ? (
        <Spinner />
      ) : (
        <div className="grid gap-4 sm:grid-cols-2">
          {types.data?.map((t) => (
            <Link
              key={t.key}
              to={`/requests/new?type=${t.key}`}
              className="group rounded-xl bg-white p-5 shadow-sm ring-1 ring-slate-200 transition hover:shadow-md hover:ring-brand-200 focus-visible:outline-2 focus-visible:outline-brand-600"
            >
              <div className="flex items-start gap-4">
                <TypeIcon icon={t.icon} color={t.color} />
                <div className="flex-1">
                  <div className="flex items-center justify-between">
                    <h2 className="text-sm font-semibold text-slate-900">{t.name}</h2>
                    <ArrowRight
                      className="size-4 text-slate-300 transition group-hover:translate-x-0.5 group-hover:text-brand-700"
                      aria-hidden
                    />
                  </div>
                  <p className="mt-1 text-sm text-slate-600">{t.description}</p>
                </div>
              </div>
            </Link>
          ))}
        </div>
      )}

      <Card className="mt-10 overflow-hidden">
        <CardHeader
          title="Your recent tickets"
          actions={
            recent.data && recent.data.total > 0 && (
              <Link to="/tickets" className="text-sm font-medium text-brand-700 hover:underline">
                See all {recent.data.total}
              </Link>
            )
          }
        />
        {recent.isPending ? (
          <div className="p-5">
            <Spinner />
          </div>
        ) : recent.data && recent.data.items.length > 0 ? (
          <TicketTable tickets={recent.data.items} mode="mine" />
        ) : (
          <EmptyState icon={Inbox} title="No tickets yet">
            When you open a request it shows up here with its status and who's working on it.
          </EmptyState>
        )}
      </Card>
    </>
  );
}

function QueueStat({ to, label, value }: { to: string; label: string; value: number }) {
  return (
    <Link
      to={to}
      className="flex items-center justify-between rounded-xl bg-white p-5 shadow-sm ring-1 ring-slate-200 transition hover:ring-brand-200"
    >
      <span className="text-sm text-slate-600">{label}</span>
      <span className="text-2xl font-semibold text-slate-900 tabular-nums">{value}</span>
    </Link>
  );
}
