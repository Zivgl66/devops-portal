import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil, Plus, Server } from "lucide-react";
import { useState } from "react";

import { useApi } from "../../auth/useMe";
import {
  Badge,
  Button,
  Card,
  Dialog,
  EmptyState,
  Field,
  Input,
  PageHeader,
  Select,
  Spinner,
  Textarea,
} from "../../components/ui";
import { ApiError, jsonBody } from "../../lib/api";
import type { CategoryAdmin, ServiceAdmin, TeamRow } from "../../lib/types";

// --- services ------------------------------------------------------------------------------

export function ServicesPage() {
  const api = useApi();
  const services = useQuery({
    queryKey: ["admin", "services"],
    queryFn: () => api<ServiceAdmin[]>("/api/admin/services"),
  });
  const [editing, setEditing] = useState<ServiceAdmin | "new" | null>(null);

  return (
    <>
      <PageHeader
        title="Services"
        subtitle="The service catalog. People pick a service on their request; later the diagnosis agent uses it to know where to look."
        actions={
          <Button onClick={() => setEditing("new")}>
            <Plus className="size-4" aria-hidden /> New service
          </Button>
        }
      />
      <Card className="overflow-hidden">
        {services.isPending ? (
          <div className="p-6">
            <Spinner />
          </div>
        ) : services.data?.length === 0 ? (
          <EmptyState icon={Server} title="No services yet">
            Add the systems people usually ask about: CI, clusters, databases, shared tools.
          </EmptyState>
        ) : (
          <table className="min-w-full text-sm">
            <thead className="bg-slate-50 text-left text-xs font-medium tracking-wide text-slate-500 uppercase">
              <tr>
                <th className="px-5 py-3">Service</th>
                <th className="px-3 py-3">Owner team</th>
                <th className="px-3 py-3">State</th>
                <th className="px-5 py-3" />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {services.data?.map((s) => (
                <tr key={s.id}>
                  <td className="px-5 py-3">
                    <div className="font-medium text-slate-900">{s.name}</div>
                    {s.description && <div className="text-xs text-slate-500">{s.description}</div>}
                  </td>
                  <td className="px-3 py-3 text-slate-700">{s.owner_team?.name ?? "—"}</td>
                  <td className="px-3 py-3">
                    {s.is_active ? <Badge tone="emerald">Active</Badge> : <Badge>Retired</Badge>}
                  </td>
                  <td className="px-5 py-3 text-right">
                    <Button size="sm" variant="ghost" onClick={() => setEditing(s)}>
                      <Pencil className="size-3.5" aria-hidden /> Edit
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      {editing && <ServiceDialog service={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
    </>
  );
}

function ServiceDialog({ service, onClose }: { service: ServiceAdmin | null; onClose: () => void }) {
  const api = useApi();
  const queryClient = useQueryClient();
  const teams = useQuery({ queryKey: ["admin", "teams"], queryFn: () => api<TeamRow[]>("/api/admin/teams") });
  const [name, setName] = useState(service?.name ?? "");
  const [description, setDescription] = useState(service?.description ?? "");
  const [owner, setOwner] = useState(service?.owner_team?.id ?? "");
  const [active, setActive] = useState(service?.is_active ?? true);

  const save = useMutation({
    mutationFn: () => {
      const body = { name, description, owner_team_id: owner || null };
      return service
        ? api(`/api/admin/services/${service.id}`, {
            method: "PATCH",
            body: JSON.stringify({ ...body, is_active: active }),
          })
        : api("/api/admin/services", jsonBody(body));
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["admin", "services"] });
      void queryClient.invalidateQueries({ queryKey: ["services"] });
      onClose();
    },
  });
  const error = save.error instanceof ApiError ? save.error : null;

  return (
    <Dialog
      open
      title={service ? `Edit ${service.name}` : "New service"}
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button busy={save.isPending} disabled={!name.trim()} onClick={() => save.mutate()}>
            Save
          </Button>
        </>
      }
    >
      <Field label="Name" required error={error?.fields.name ?? (error && !Object.keys(error.fields).length ? error.message : undefined)}>
        {(a11y) => <Input {...a11y} autoFocus value={name} onChange={(e) => setName(e.target.value)} />}
      </Field>
      <Field label="Description">
        {(a11y) => (
          <Textarea {...a11y} rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
        )}
      </Field>
      <Field label="Owner team">
        {(a11y) => (
          <Select {...a11y} value={owner} onChange={(e) => setOwner(e.target.value)}>
            <option value="">None</option>
            {teams.data?.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </Select>
        )}
      </Field>
      {service && (
        <label className="flex items-center gap-2 text-sm text-slate-700">
          <input
            type="checkbox"
            checked={active}
            onChange={(e) => setActive(e.target.checked)}
            className="size-4 rounded border-slate-300 text-brand-700"
          />
          Active (retired services can't be picked on new requests)
        </label>
      )}
    </Dialog>
  );
}

// --- resolution categories ---------------------------------------------------------------------

export function CategoriesPage() {
  const api = useApi();
  const queryClient = useQueryClient();
  const categories = useQuery({
    queryKey: ["admin", "categories"],
    queryFn: () => api<CategoryAdmin[]>("/api/admin/resolution-categories"),
  });
  const [editing, setEditing] = useState<CategoryAdmin | "new" | null>(null);

  const toggle = useMutation({
    mutationFn: (c: CategoryAdmin) =>
      api(`/api/admin/resolution-categories/${c.id}`, {
        method: "PATCH",
        body: JSON.stringify({ is_active: !c.is_active }),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["admin", "categories"] });
      void queryClient.invalidateQueries({ queryKey: ["resolution-categories"] });
    },
  });

  return (
    <>
      <PageHeader
        title="Resolution categories"
        subtitle="Required when resolving a ticket. They become the 'why' breakdown on the dashboard."
        actions={
          <Button onClick={() => setEditing("new")}>
            <Plus className="size-4" aria-hidden /> New category
          </Button>
        }
      />
      <Card className="overflow-hidden">
        {categories.isPending ? (
          <div className="p-6">
            <Spinner />
          </div>
        ) : (
          <ul className="divide-y divide-slate-100">
            {categories.data?.map((c) => (
              <li key={c.id} className="flex items-center gap-4 px-5 py-3">
                <div className="min-w-0 flex-1">
                  <div className={c.is_active ? "text-sm font-medium text-slate-900" : "text-sm text-slate-400 line-through"}>
                    {c.name}
                  </div>
                  {c.description && <div className="text-xs text-slate-500">{c.description}</div>}
                </div>
                <Button size="sm" variant="ghost" onClick={() => setEditing(c)}>
                  <Pencil className="size-3.5" aria-hidden /> Edit
                </Button>
                <Button size="sm" variant="secondary" onClick={() => toggle.mutate(c)}>
                  {c.is_active ? "Retire" : "Restore"}
                </Button>
              </li>
            ))}
          </ul>
        )}
      </Card>
      {editing && <CategoryDialog category={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
    </>
  );
}

function CategoryDialog({ category, onClose }: { category: CategoryAdmin | null; onClose: () => void }) {
  const api = useApi();
  const queryClient = useQueryClient();
  const [name, setName] = useState(category?.name ?? "");
  const [description, setDescription] = useState(category?.description ?? "");
  const save = useMutation({
    mutationFn: () =>
      category
        ? api(`/api/admin/resolution-categories/${category.id}`, {
            method: "PATCH",
            body: JSON.stringify({ name, description }),
          })
        : api("/api/admin/resolution-categories", jsonBody({ name, description })),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["admin", "categories"] });
      void queryClient.invalidateQueries({ queryKey: ["resolution-categories"] });
      onClose();
    },
  });

  return (
    <Dialog
      open
      title={category ? "Edit category" : "New category"}
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button busy={save.isPending} disabled={!name.trim()} onClick={() => save.mutate()}>
            Save
          </Button>
        </>
      }
    >
      <Field label="Name" required error={save.error?.message}>
        {(a11y) => <Input {...a11y} autoFocus value={name} onChange={(e) => setName(e.target.value)} />}
      </Field>
      <Field label="Description">
        {(a11y) => <Input {...a11y} value={description} onChange={(e) => setDescription(e.target.value)} />}
      </Field>
    </Dialog>
  );
}
