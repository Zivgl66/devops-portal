import { useQuery, useQueryClient } from "@tanstack/react-query";
import { GitBranch, PlugZap, Plus } from "lucide-react";
import { useState } from "react";

import { useApi } from "../../auth/useMe";
import {
  Badge,
  Button,
  Card,
  Dialog,
  ErrorBanner,
  Field,
  Input,
  PageHeader,
  SearchInput,
  Select,
  Spinner,
  Textarea,
} from "../../components/ui";
import { ApiError, jsonBody } from "../../lib/api";
import { matches, summaryText } from "../../lib/lists";
import {
  formFields,
  groupConnectors,
  statusLabel,
  type CatalogCategory,
  type CatalogItem,
  type GroupedItem,
  type ConnectorRow,
  type ConnectorType,
  type FormField,
} from "../../lib/connectors";

const SOURCE: Record<ConnectorRow["source"], { label: string; tone: "violet" | "brand" | "amber" }> = {
  git: { label: "Managed in Git", tone: "violet" },
  ui: { label: "Added here", tone: "brand" },
  env: { label: "From environment (deprecated)", tone: "amber" },
};

export function ConnectorsPage() {
  const api = useApi();
  const queryClient = useQueryClient();
  const list = useQuery({ queryKey: ["connectors"], queryFn: () => api<ConnectorRow[]>("/api/admin/connectors") });
  const types = useQuery({
    queryKey: ["connector-types"],
    queryFn: () => api<ConnectorType[]>("/api/admin/connectors/types"),
    staleTime: Infinity,
  });
  const catalog = useQuery({
    queryKey: ["connector-catalog"],
    queryFn: () => api<CatalogCategory[]>("/api/admin/connectors/catalog"),
    staleTime: Infinity,
  });
  const [editing, setEditing] = useState<{ row: ConnectorRow | null; type?: string } | null>(null);
  const [testing, setTesting] = useState<string | null>(null);

  const set = (rows: ConnectorRow[]) => queryClient.setQueryData(["connectors"], rows);

  async function test(name: string) {
    setTesting(name);
    try {
      await api(`/api/admin/connectors/${name}/test`, jsonBody({}));
      await queryClient.invalidateQueries({ queryKey: ["connectors"] });
    } finally {
      setTesting(null);
    }
  }

  async function remove(name: string) {
    if (!window.confirm(`Delete the connector "${name}"?`)) return;
    set(await api<ConnectorRow[]>(`/api/admin/connectors/${name}`, { method: "DELETE" }));
  }

  const typeOf = (name: string) => types.data?.find((t) => t.type === name);
  const [query, setQuery] = useState("");
  const all = catalog.data && list.data ? groupConnectors(catalog.data, list.data) : null;
  const groups = all
    ?.map((g) => ({
      ...g,
      items: g.items.filter((i) =>
        matches(query, i.type, i.label, i.description, g.label, ...i.connectors.map((c) => c.name)),
      ),
    }))
    .filter((g) => g.items.length > 0);
  const typeCount = all?.reduce((n, g) => n + g.items.length, 0) ?? 0;
  const shownCount = groups?.reduce((n, g) => n + g.items.length, 0) ?? 0;
  const error = list.error ?? catalog.error;

  return (
    <>
      <PageHeader
        title="Connectors"
        subtitle="Every integration the portal talks to, grouped by kind. Connectors from the Helm chart are managed in Git and read-only here; secrets are never shown. Planned ones show what's coming."
      />
      {error && <ErrorBanner>{error.message}</ErrorBanner>}
      <SearchInput value={query} onChange={setQuery} placeholder="Search type / name / category…" label="Search connectors" />
      <p className="mt-4 mb-4 text-sm text-slate-500" data-testid="list-summary">
        {summaryText(shownCount, typeCount, "connector types")} · {list.data?.length ?? 0} configured
      </p>
      {!groups ? (
        <Spinner />
      ) : (
        <div className="space-y-8" data-testid="connectors">
          {groups.map((group) => (
            <section key={group.key} aria-labelledby={`cat-${group.key}`} data-testid={`category-${group.key}`}>
              <h2 id={`cat-${group.key}`} className="mb-3 text-sm font-semibold tracking-wide text-slate-500 uppercase">
                {group.label}
              </h2>
              <div className="space-y-3">
                {group.items.map((item) =>
                  item.configurable ? (
                    <div key={item.type} className="space-y-3">
                      {item.connectors.map((c) => (
                        <ConnectorCard
                          key={c.name}
                          c={c}
                          kind={typeOf(c.type)}
                          testing={testing === c.name}
                          onTest={() => void test(c.name)}
                          onEdit={() => setEditing({ row: c })}
                          onRemove={() => void remove(c.name)}
                        />
                      ))}
                      <AvailableCard
                        item={item}
                        configured={item.connectors.length > 0}
                        onAdd={() => setEditing({ row: null, type: item.type })}
                      />
                    </div>
                  ) : item.connectors.length > 0 ? (
                    item.connectors.map((c) => (
                      <ConnectorCard key={c.name} c={c} kind={typeOf(c.type)} testing={testing === c.name}
                        onTest={() => void test(c.name)} onEdit={() => setEditing({ row: c })} onRemove={() => void remove(c.name)} />
                    ))
                  ) : (
                    <PlannedCard key={item.type} item={item} />
                  ),
                )}
              </div>
            </section>
          ))}
        </div>
      )}
      {editing && types.data && (
        <ConnectorDialog
          row={editing.row}
          initialType={editing.type}
          types={types.data}
          onClose={() => setEditing(null)}
          onSaved={(rows) => {
            set(rows);
            setEditing(null);
          }}
        />
      )}
    </>
  );
}

function ToolChips({ item }: { item: CatalogItem }) {
  if (!item.read_tools.length && !item.write_tools.length) return null;
  return (
    <div className="mt-2 flex flex-wrap gap-1.5">
      {item.read_tools.map((t) => (
        <Badge key={t} tone="sky">{t}</Badge>
      ))}
      {item.write_tools.map((t) => (
        <Badge key={t} tone="orange" className="gap-1">
          {t} · write
        </Badge>
      ))}
    </div>
  );
}

/** A type you can configure: "Add" (or "Add another" when one exists). */
function AvailableCard({ item, configured, onAdd }: { item: GroupedItem; configured: boolean; onAdd: () => void }) {
  return (
    <div
      className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-dashed border-slate-300 bg-white/60 px-5 py-3"
      data-testid={`type-${item.type}`}
    >
      <div className="min-w-0">
        <div className="flex items-center gap-2">
          <span className="text-sm font-medium text-slate-900">{item.label}</span>
          {!configured && <Badge>Not configured</Badge>}
        </div>
        {!configured && <p className="mt-0.5 text-xs text-slate-500">{item.description}</p>}
      </div>
      <Button variant="secondary" size="sm" onClick={onAdd}>
        <Plus className="size-3.5" aria-hidden /> {configured ? "Add another" : `Add ${item.label}`}
      </Button>
    </div>
  );
}

/** A type that isn't configurable yet: planned, or still on PORTAL_* settings. */
function PlannedCard({ item }: { item: CatalogItem }) {
  return (
    <div
      className="rounded-xl bg-slate-50 px-5 py-4 opacity-80 ring-1 ring-slate-200"
      aria-disabled="true"
      data-testid={`type-${item.type}`}
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-medium text-slate-700">{item.label}</span>
        <Badge tone={item.status === "settings" ? "amber" : "slate"}>{statusLabel(item)}</Badge>
      </div>
      <p className="mt-1 text-sm text-slate-500">{item.description}</p>
      <ToolChips item={item} />
      {item.notes.map((n) => (
        <p key={n} className="mt-1 text-xs text-slate-500">{n}</p>
      ))}
    </div>
  );
}

function ConnectorCard({
  c,
  kind,
  testing,
  onTest,
  onEdit,
  onRemove,
}: {
  c: ConnectorRow;
  kind?: ConnectorType;
  testing: boolean;
  onTest: () => void;
  onEdit: () => void;
  onRemove: () => void;
}) {
  const source = SOURCE[c.source];
  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="font-mono text-sm font-semibold text-slate-900">{c.name}</h3>
            <span className="text-sm text-slate-500">{kind?.label ?? c.type}</span>
            <Badge tone={source.tone}>
              {c.source === "git" && <GitBranch className="size-3" aria-hidden />}
              {source.label}
            </Badge>
            {c.in_use && <Badge tone="emerald">In use</Badge>}
            {!c.enabled && <Badge>Disabled</Badge>}
            {kind && !kind.writes && <Badge tone="sky">Read-only</Badge>}
          </div>
          {kind && <p className="mt-1 text-sm text-slate-600">{kind.description}</p>}
        </div>
        <div className="flex gap-2">
          <Button variant="secondary" size="sm" busy={testing} onClick={onTest}>
            <PlugZap className="size-3.5" aria-hidden /> Test connection
          </Button>
          {c.source === "ui" && (
            <>
              <Button variant="secondary" size="sm" onClick={onEdit}>
                Edit
              </Button>
              <Button variant="ghost" size="sm" onClick={onRemove}>
                Delete
              </Button>
            </>
          )}
        </div>
      </div>
      {c.error && (
        <div className="mt-3">
          <ErrorBanner>{c.error}</ErrorBanner>
        </div>
      )}
      {!c.error && (
        <dl className="mt-4 grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2 lg:grid-cols-3">
          {Object.entries(c.config).map(([key, value]) => (
            <div key={key} className="min-w-0">
              <dt className="text-xs text-slate-500">{key}</dt>
              <dd className="truncate text-slate-800" title={String(value)}>{value === "" ? "—" : String(value)}</dd>
            </div>
          ))}
          {Object.entries(c.secrets).map(([key, isSet]) => (
            <div key={key}>
              <dt className="text-xs text-slate-500">{key} (secret)</dt>
              <dd className={isSet ? "text-slate-800" : "text-slate-500"}>{isSet ? "Set" : "Not set"}</dd>
            </div>
          ))}
        </dl>
      )}
      {c.last_test && (
        <p
          className={`mt-3 text-xs ${c.last_test.ok ? "text-emerald-700" : "text-rose-700"}`}
          data-testid={`test-${c.name}`}
        >
          {c.last_test.ok ? "Connection OK" : "Connection failed"}: {c.last_test.message}
        </p>
      )}
    </Card>
  );
}

function ConnectorDialog({
  row,
  initialType,
  types,
  onClose,
  onSaved,
}: {
  row: ConnectorRow | null;
  initialType?: string;
  types: ConnectorType[];
  onClose: () => void;
  onSaved: (rows: ConnectorRow[]) => void;
}) {
  const api = useApi();
  const [typeName, setTypeName] = useState(row?.type ?? initialType ?? types[0].type);
  const kind = types.find((t) => t.type === typeName)!;
  const fields = formFields(kind.schema);
  const [name, setName] = useState(row?.name ?? typeName);
  const [enabled, setEnabled] = useState(row?.enabled ?? true);
  const [config, setConfig] = useState<Record<string, unknown>>(
    row?.config ?? Object.fromEntries(fields.map((f) => [f.key, f.default])),
  );
  const [secrets, setSecrets] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function save() {
    setBusy(true);
    setError(null);
    try {
      const body = { name, type: typeName, enabled, config, secrets };
      const rows = row
        ? await api<ConnectorRow[]>(`/api/admin/connectors/${row.name}`, { method: "PUT", body: JSON.stringify(body) })
        : await api<ConnectorRow[]>("/api/admin/connectors", jsonBody(body));
      onSaved(rows);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't save the connector");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      open
      title={row ? `Edit ${row.name}` : "Add a connector"}
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button busy={busy} onClick={() => void save()}>
            Save
          </Button>
        </>
      }
    >
      {error && <ErrorBanner>{error}</ErrorBanner>}
      {!row && (
        <Field label="Type">
          {(a) => (
            <Select
              {...a}
              value={typeName}
              onChange={(e) => {
                const next = types.find((t) => t.type === e.target.value)!;
                setTypeName(next.type);
                setName(next.type);
                setConfig(Object.fromEntries(formFields(next.schema).map((f) => [f.key, f.default])));
              }}
            >
              {types.map((t) => (
                <option key={t.type} value={t.type}>
                  {t.label}
                </option>
              ))}
            </Select>
          )}
        </Field>
      )}
      <Field label="Name" required help="Lowercase letters, digits and dashes. The one named like its type is used first.">
        {(a) => <Input {...a} value={name} disabled={Boolean(row)} onChange={(e) => setName(e.target.value)} />}
      </Field>
      {fields.map((f) => (
        <ConfigField key={f.key} field={f} value={config[f.key]} onChange={(v) => setConfig({ ...config, [f.key]: v })} />
      ))}
      {kind.secret_fields.map((key) => (
        <Field
          key={key}
          label={`${key} (secret)`}
          help={row?.secrets[key] ? "A value is saved. Leave empty to keep it." : "Stored encrypted; never shown again."}
        >
          {(a) => (
            <Input
              {...a}
              type="password"
              autoComplete="new-password"
              value={secrets[key] ?? ""}
              onChange={(e) => setSecrets({ ...secrets, [key]: e.target.value })}
            />
          )}
        </Field>
      ))}
      <label className="flex items-center gap-2 text-sm text-slate-700">
        <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} className="size-4 rounded" />
        Enabled
      </label>
    </Dialog>
  );
}

function ConfigField({
  field,
  value,
  onChange,
}: {
  field: FormField;
  value: unknown;
  onChange: (v: unknown) => void;
}) {
  if (field.kind === "list" || field.kind === "json") return <StructuredField field={field} value={value} onChange={onChange} />;
  if (field.kind === "boolean") {
    return (
      <label className="flex items-center gap-2 text-sm text-slate-700">
        <input type="checkbox" checked={Boolean(value)} onChange={(e) => onChange(e.target.checked)} className="size-4 rounded" />
        {field.label}
      </label>
    );
  }
  return (
    <Field label={field.label} help={field.help}>
      {(a) =>
        field.kind === "enum" ? (
          <Select {...a} value={String(value ?? "")} onChange={(e) => onChange(e.target.value)}>
            {field.options.map((o) => (
              <option key={o} value={o}>
                {o === "" ? "(default)" : o}
              </option>
            ))}
          </Select>
        ) : (
          <Input
            {...a}
            type={field.kind === "number" ? "number" : "text"}
            value={String(value ?? "")}
            onChange={(e) => onChange(field.kind === "number" ? Number(e.target.value) : e.target.value)}
          />
        )
      }
    </Field>
  );
}

/** Lists as comma-separated text, anything structured as JSON. Keeps the raw text while typing. */
function StructuredField({ field, value, onChange }: { field: FormField; value: unknown; onChange: (v: unknown) => void }) {
  const list = field.kind === "list";
  const [text, setText] = useState(() =>
    list ? (Array.isArray(value) ? value.join(", ") : String(value ?? "")) : JSON.stringify(value ?? field.default, null, 2),
  );
  const [bad, setBad] = useState(false);
  return (
    <Field label={field.label} help={list ? `${field.help ?? ""} (comma-separated)`.trim() : `${field.help ?? ""} (JSON)`.trim()} error={bad ? "Not valid JSON" : undefined}>
      {(a) =>
        list ? (
          <Input
            {...a}
            value={text}
            onChange={(e) => {
              setText(e.target.value);
              onChange(e.target.value.split(",").map((x) => x.trim()).filter(Boolean));
            }}
          />
        ) : (
          <Textarea
            {...a}
            rows={4}
            className="font-mono text-xs"
            value={text}
            onChange={(e) => {
              setText(e.target.value);
              try {
                onChange(JSON.parse(e.target.value));
                setBad(false);
              } catch {
                setBad(true);
              }
            }}
          />
        )
      }
    </Field>
  );
}
