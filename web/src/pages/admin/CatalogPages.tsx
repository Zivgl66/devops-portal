import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil, Plus, Server } from "lucide-react";
import { useState } from "react";

import { useApi } from "../../auth/useMe";
import {
  Badge,
  Button,
  Card,
  DataTable,
  Dialog,
  EmptyState,
  Field,
  Input,
  KeyText,
  ListFooter,
  ListSummary,
  PageHeader,
  SearchInput,
  Select,
  Spinner,
  Textarea,
} from "../../components/ui";
import { useClientList } from "../../lib/lists";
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
  const list = useClientList(services.data, (s) => [s.name, s.description, s.owner_team?.name]);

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
      <SearchInput value={list.query} onChange={list.setQuery} placeholder="Search name / description / owner team…" label="Search services" />
      <ListSummary shown={list.visible.length} total={list.total} noun="services" pageSize={list.pageSize} onPageSize={list.setPageSize} />
      {services.isPending ? (
        <Card className="p-6">
          <Spinner />
        </Card>
      ) : services.data?.length === 0 ? (
        <Card>
          <EmptyState icon={Server} title="No services yet">
            Add the systems people usually ask about: CI, clusters, databases, shared tools.
          </EmptyState>
        </Card>
      ) : (
        <DataTable head={["Service", "Owner team", "Runs on", "State", ""]}>
          {list.visible.map((s) => (
            <tr key={s.id}>
              <td>
                <KeyText>{s.name}</KeyText>
                {s.description && <div className="mt-0.5 text-xs text-slate-500">{s.description}</div>}
              </td>
              <td className="text-slate-700">{s.owner_team?.name ?? "—"}</td>
              <td className="text-xs text-slate-600">{runsOn(s.infra)}</td>
              <td>{s.is_active ? <Badge tone="emerald">Active</Badge> : <Badge>Retired</Badge>}</td>
              <td className="text-right">
                <Button size="sm" variant="ghost" onClick={() => setEditing(s)}>
                  <Pencil className="size-3.5" aria-hidden /> Edit
                </Button>
              </td>
            </tr>
          ))}
        </DataTable>
      )}
      <ListFooter page={list.page} pageSize={list.pageSize} total={list.total} onPage={list.setPage} />
      {editing && <ServiceDialog service={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
    </>
  );
}

function runsOn(infra: ServiceAdmin["infra"]): string {
  const k = infra.kubernetes;
  if (!k) return "—";
  return `k8s ${k.connector ? `${k.connector}/` : ""}${k.namespace}${k.deployment ? ` · ${k.deployment}` : ""}`;
}

function ServiceDialog({ service, onClose }: { service: ServiceAdmin | null; onClose: () => void }) {
  const api = useApi();
  const queryClient = useQueryClient();
  const teams = useQuery({ queryKey: ["admin", "teams"], queryFn: () => api<TeamRow[]>("/api/admin/teams") });
  const [name, setName] = useState(service?.name ?? "");
  const [description, setDescription] = useState(service?.description ?? "");
  const [owner, setOwner] = useState(service?.owner_team?.id ?? "");
  const [active, setActive] = useState(service?.is_active ?? true);
  const k8s = service?.infra.kubernetes;
  const [kube, setKube] = useState({
    connector: k8s?.connector ?? "",
    namespace: k8s?.namespace ?? "",
    deployment: k8s?.deployment ?? "",
    label_selector: k8s?.label_selector ?? "",
  });
  const connectors = useQuery({
    queryKey: ["admin", "connectors"],
    queryFn: () => api<{ name: string; type: string }[]>("/api/admin/connectors"),
  });
  const clusters = connectors.data?.filter((c) => c.type === "kubernetes") ?? [];

  const save = useMutation({
    mutationFn: () => {
      const infra = kube.namespace.trim()
        ? { kubernetes: { ...kube, namespace: kube.namespace.trim() } }
        : {};
      const body = { name, description, owner_team_id: owner || null, infra };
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
      <fieldset className="space-y-3 rounded-lg p-3 ring-1 ring-slate-200">
        <legend className="px-1 text-sm font-medium text-slate-800">Where it runs (Kubernetes)</legend>
        <p className="text-xs text-slate-500">
          The diagnosis agent starts here. Leave the namespace empty if the service doesn't run on a
          cluster the portal can read.
        </p>
        {error?.fields.namespace && <p className="text-xs text-rose-700">{error.fields.namespace}</p>}
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Cluster" help="A Kubernetes connector">
            {(a11y) => (
              <Select {...a11y} value={kube.connector} onChange={(e) => setKube({ ...kube, connector: e.target.value })}>
                <option value="">Default</option>
                {clusters.map((c) => (
                  <option key={c.name} value={c.name}>
                    {c.name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label="Namespace">
            {(a11y) => (
              <Input {...a11y} value={kube.namespace} placeholder="shop" onChange={(e) => setKube({ ...kube, namespace: e.target.value })} />
            )}
          </Field>
          <Field label="Deployment">
            {(a11y) => (
              <Input {...a11y} value={kube.deployment} placeholder="checkout-api" onChange={(e) => setKube({ ...kube, deployment: e.target.value })} />
            )}
          </Field>
          <Field label="Pod label selector">
            {(a11y) => (
              <Input {...a11y} value={kube.label_selector} placeholder="app=checkout-api" onChange={(e) => setKube({ ...kube, label_selector: e.target.value })} />
            )}
          </Field>
        </div>
      </fieldset>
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
  const cats = useClientList(categories.data, (c) => [c.name, c.description]);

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
      <SearchInput value={cats.query} onChange={cats.setQuery} placeholder="Search name / description…" label="Search categories" />
      <ListSummary shown={cats.visible.length} total={cats.total} noun="categories" pageSize={cats.pageSize} onPageSize={cats.setPageSize} />
      {categories.isPending ? (
        <Card className="p-6">
          <Spinner />
        </Card>
      ) : (
        <DataTable head={["Category", "State", ""]}>
          {cats.visible.map((c) => (
            <tr key={c.id}>
              <td>
                <div className={c.is_active ? "font-medium text-slate-900" : "text-slate-400 line-through"}>{c.name}</div>
                {c.description && <div className="mt-0.5 text-xs text-slate-500">{c.description}</div>}
              </td>
              <td>{c.is_active ? <Badge tone="emerald">Active</Badge> : <Badge>Retired</Badge>}</td>
              <td className="text-right whitespace-nowrap">
                <Button size="sm" variant="ghost" onClick={() => setEditing(c)}>
                  <Pencil className="size-3.5" aria-hidden /> Edit
                </Button>
                <Button size="sm" variant="secondary" className="ml-2" onClick={() => toggle.mutate(c)}>
                  {c.is_active ? "Retire" : "Restore"}
                </Button>
              </td>
            </tr>
          ))}
        </DataTable>
      )}
      <ListFooter page={cats.page} pageSize={cats.pageSize} total={cats.total} onPage={cats.setPage} />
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
