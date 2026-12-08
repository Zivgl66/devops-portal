import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { Link } from "react-router";

import { useApi } from "../../auth/useMe";
import { Badge, Button, ListFooter, ListSummary, PageHeader, SearchInput, Spinner, TypeIcon } from "../../components/ui";
import { useClientList } from "../../lib/lists";
import type { TicketTypeAdmin } from "../../lib/types";

export function TicketTypesPage() {
  const api = useApi();
  const types = useQuery({
    queryKey: ["admin", "ticket-types"],
    queryFn: () => api<TicketTypeAdmin[]>("/api/admin/ticket-types"),
  });
  const list = useClientList(types.data, (t) => [t.name, t.key, t.description]);

  return (
    <>
      <PageHeader
        title="Ticket types"
        subtitle="Each type has its own form. Editing a form publishes a new version; existing tickets keep theirs."
        actions={
          <Link to="/admin/ticket-types/new">
            <Button>
              <Plus className="size-4" aria-hidden /> New ticket type
            </Button>
          </Link>
        }
      />
      <SearchInput value={list.query} onChange={list.setQuery} placeholder="Search name / key / description…" label="Search ticket types" />
      <ListSummary shown={list.visible.length} total={list.total} noun="types" pageSize={list.pageSize} onPageSize={list.setPageSize} />
      {types.isPending ? (
        <Spinner />
      ) : (
        <div className="grid gap-4 lg:grid-cols-2">
          {list.visible.map((t) => (
            <Link
              key={t.id}
              to={`/admin/ticket-types/${t.id}`}
              className="rounded-xl bg-white p-5 shadow-sm ring-1 ring-slate-200 transition hover:shadow-md hover:ring-brand-200"
            >
              <div className="flex items-start gap-4">
                <TypeIcon icon={t.icon} color={t.color} />
                <div className="min-w-0 flex-1">
                  <div className="flex items-start justify-between gap-2">
                    <h2 className="min-w-0 text-sm font-semibold break-words text-slate-900">{t.name}</h2>
                    {t.is_active ? <Badge tone="emerald">Active</Badge> : <Badge>Hidden</Badge>}
                  </div>
                  <p className="mt-1 line-clamp-2 text-sm text-slate-600">{t.description}</p>
                  <p className="mt-3 text-xs text-slate-500">
                    <span className="font-mono">{t.key}</span> · form v{t.form_version} · {t.fields.length} field
                    {t.fields.length === 1 ? "" : "s"} · {t.ticket_count} ticket{t.ticket_count === 1 ? "" : "s"}
                    {t.default_assignee && <> · auto-assigns {t.default_assignee.name}</>}
                  </p>
                </div>
              </div>
            </Link>
          ))}
        </div>
      )}
      <ListFooter page={list.page} pageSize={list.pageSize} total={list.total} onPage={list.setPage} />
    </>
  );
}
