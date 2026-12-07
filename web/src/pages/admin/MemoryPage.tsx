import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Brain, Plus } from "lucide-react";
import { useState } from "react";

import { useApi } from "../../auth/useMe";
import {
  Badge,
  Button,
  Card,
  Dialog,
  EmptyState,
  ErrorBanner,
  Field,
  Input,
  ListFooter,
  ListSummary,
  PageHeader,
  SearchInput,
  Select,
  Spinner,
  Textarea,
} from "../../components/ui";
import { ApiError, jsonBody } from "../../lib/api";
import { useClientList } from "../../lib/lists";

type Source = "manual" | "runbook" | "doc" | "service_note";

interface MemoryItem {
  id: string;
  source: Source;
  title: string;
  content: string;
  fix: string;
  shareable: boolean;
  embedded: boolean;
  updated_at: string;
}

interface MemoryList {
  counts: Record<string, number>;
  items: MemoryItem[];
}

export const SOURCE_LABEL: Record<string, string> = {
  ticket_fix: "Ticket fixes",
  manual: "Notes",
  runbook: "Runbooks",
  doc: "Docs",
  service_note: "Service notes",
};

const EMPTY = { source: "runbook" as Source, title: "", content: "", fix: "", shareable: false };

/** Admin > Memory: what the assistant knows besides ticket fixes (runbooks, docs, notes). */
export function MemoryPage() {
  const api = useApi();
  const queryClient = useQueryClient();
  const memory = useQuery({ queryKey: ["memory"], queryFn: () => api<MemoryList>("/api/admin/memory") });
  const [editing, setEditing] = useState<{ id: string | null; form: typeof EMPTY } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function save() {
    if (!editing) return;
    setBusy(true);
    setError(null);
    try {
      const data = editing.id
        ? await api<MemoryList>(`/api/admin/memory/${editing.id}`, { method: "PUT", body: JSON.stringify(editing.form) })
        : await api<MemoryList>("/api/admin/memory", jsonBody(editing.form));
      queryClient.setQueryData(["memory"], data);
      setEditing(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't save");
    } finally {
      setBusy(false);
    }
  }

  async function remove(item: MemoryItem) {
    if (!window.confirm(`Delete "${item.title}" from the assistant's memory?`)) return;
    queryClient.setQueryData(["memory"], await api<MemoryList>(`/api/admin/memory/${item.id}`, { method: "DELETE" }));
  }

  const counts = memory.data?.counts ?? {};
  const list = useClientList(memory.data?.items, (m) => [m.title, m.content, m.fix, SOURCE_LABEL[m.source]]);
  return (
    <>
      <PageHeader
        title="Memory"
        subtitle="What the assistant draws on. Approved ticket fixes are added on each ticket; add runbooks, docs and service notes here."
        actions={
          <Button onClick={() => setEditing({ id: null, form: EMPTY })}>
            <Plus className="size-4" aria-hidden /> Add to memory
          </Button>
        }
      />
      {memory.isError && <ErrorBanner>{memory.error.message}</ErrorBanner>}
      {memory.isPending ? (
        <Spinner />
      ) : (
        <>
          <div className="mb-4 flex flex-wrap gap-2" data-testid="memory-counts">
            {Object.entries(SOURCE_LABEL).map(([key, label]) => (
              <Badge key={key} tone={counts[key] ? "brand" : "slate"}>
                {label}: {counts[key] ?? 0}
              </Badge>
            ))}
          </div>
          <SearchInput value={list.query} onChange={list.setQuery} placeholder="Search title / content / kind…" label="Search memory" />
          <ListSummary shown={list.visible.length} total={list.total} noun="entries" pageSize={list.pageSize} onPageSize={list.setPageSize} />
          {memory.data?.items.length === 0 ? (
            <Card>
              <EmptyState icon={Brain} title="Nothing added yet">
                Add a runbook or a note and the assistant suggests it when someone describes that problem.
              </EmptyState>
            </Card>
          ) : (
            <div className="space-y-3">
              {list.visible.map((item) => (
                <Card key={item.id} className="p-5">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="text-sm font-semibold text-slate-900">{item.title}</h2>
                        <Badge>{SOURCE_LABEL[item.source] ?? item.source}</Badge>
                        <Badge tone={item.shareable ? "emerald" : "violet"}>
                          {item.shareable ? "Shareable" : "Team only"}
                        </Badge>
                        {!item.embedded && <Badge tone="amber">Waiting to be embedded</Badge>}
                      </div>
                      <p className="mt-1 line-clamp-2 text-sm text-slate-600">{item.content}</p>
                    </div>
                    <div className="flex gap-2">
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() =>
                          setEditing({
                            id: item.id,
                            form: { source: item.source, title: item.title, content: item.content, fix: item.fix, shareable: item.shareable },
                          })
                        }
                      >
                        Edit
                      </Button>
                      <Button variant="ghost" size="sm" onClick={() => void remove(item)}>
                        Delete
                      </Button>
                    </div>
                  </div>
                </Card>
              ))}
            </div>
          )}
          <ListFooter page={list.page} pageSize={list.pageSize} total={list.total} onPage={list.setPage} />
        </>
      )}
      {editing && (
        <Dialog
          open
          title={editing.id ? "Edit memory" : "Add to memory"}
          onClose={() => setEditing(null)}
          footer={
            <>
              <Button variant="secondary" onClick={() => setEditing(null)}>
                Cancel
              </Button>
              <Button busy={busy} onClick={() => void save()}>
                Save
              </Button>
            </>
          }
        >
          {error && <ErrorBanner>{error}</ErrorBanner>}
          <Field label="Kind">
            {(a) => (
              <Select
                {...a}
                value={editing.form.source}
                onChange={(e) => setEditing({ ...editing, form: { ...editing.form, source: e.target.value as Source } })}
              >
                <option value="runbook">Runbook</option>
                <option value="doc">Doc</option>
                <option value="service_note">Service note</option>
                <option value="manual">Note</option>
              </Select>
            )}
          </Field>
          <Field label="Title" required help="The problem as someone would describe it.">
            {(a) => (
              <Input {...a} value={editing.form.title} maxLength={200}
                onChange={(e) => setEditing({ ...editing, form: { ...editing.form, title: e.target.value } })} />
            )}
          </Field>
          <Field label="Content" required>
            {(a) => (
              <Textarea {...a} rows={5} value={editing.form.content}
                onChange={(e) => setEditing({ ...editing, form: { ...editing.form, content: e.target.value } })} />
            )}
          </Field>
          <Field label="What to do" help="Optional: the steps the assistant should suggest.">
            {(a) => (
              <Textarea {...a} rows={3} value={editing.form.fix}
                onChange={(e) => setEditing({ ...editing, form: { ...editing.form, fix: e.target.value } })} />
            )}
          </Field>
          <label className="flex items-center gap-2 text-sm text-slate-700">
            <input type="checkbox" className="size-4 rounded" checked={editing.form.shareable}
              onChange={(e) => setEditing({ ...editing, form: { ...editing.form, shareable: e.target.checked } })} />
            Shareable with requesters (otherwise the DevOps team only)
          </label>
        </Dialog>
      )}
    </>
  );
}
