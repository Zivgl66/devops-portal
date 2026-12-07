import { useQuery, useQueryClient } from "@tanstack/react-query";
import { GitBranch, Plug, PlugZap, Plus } from "lucide-react";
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
  PageHeader,
  Select,
  Spinner,
} from "../../components/ui";
import { ApiError, jsonBody } from "../../lib/api";
import {
  formFields,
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
  const [editing, setEditing] = useState<{ row: ConnectorRow | null } | null>(null);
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

  return (
    <>
      <PageHeader
        title="Connectors"
        subtitle="Integrations the portal talks to. Connectors from the Helm chart are managed in Git and read-only here; secrets are never shown."
        actions={
          <Button onClick={() => setEditing({ row: null })} disabled={!types.data}>
            <Plus className="size-4" aria-hidden /> Add connector
          </Button>
        }
      />
      {list.isError && <ErrorBanner>{list.error.message}</ErrorBanner>}
      {list.isPending ? (
        <Spinner />
      ) : list.data && list.data.length === 0 ? (
        <Card>
          <EmptyState icon={Plug} title="No connectors yet">
            Add one here, or list them under <code>connectors</code> in the Helm values.
          </EmptyState>
        </Card>
      ) : (
        <div className="space-y-4" data-testid="connectors">
          {list.data?.map((c) => {
            const kind = typeOf(c.type);
            const source = SOURCE[c.source];
            return (
              <Card key={c.name} className="p-5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="font-mono text-sm font-semibold text-slate-900">{c.name}</h2>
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
                    <Button variant="secondary" size="sm" busy={testing === c.name} onClick={() => void test(c.name)}>
                      <PlugZap className="size-3.5" aria-hidden /> Test connection
                    </Button>
                    {c.source === "ui" && (
                      <>
                        <Button variant="secondary" size="sm" onClick={() => setEditing({ row: c })}>
                          Edit
                        </Button>
                        <Button variant="ghost" size="sm" onClick={() => void remove(c.name)}>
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
                        <dd className="truncate text-slate-800">{value === "" ? "—" : String(value)}</dd>
                      </div>
                    ))}
                    {Object.entries(c.secrets).map(([key, isSet]) => (
                      <div key={key}>
                        <dt className="text-xs text-slate-500">{key} (secret)</dt>
                        <dd className={isSet ? "text-slate-800" : "text-rose-700"}>{isSet ? "Set" : "Not set"}</dd>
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
          })}
        </div>
      )}
      {editing && types.data && (
        <ConnectorDialog
          row={editing.row}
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

function ConnectorDialog({
  row,
  types,
  onClose,
  onSaved,
}: {
  row: ConnectorRow | null;
  types: ConnectorType[];
  onClose: () => void;
  onSaved: (rows: ConnectorRow[]) => void;
}) {
  const api = useApi();
  const [typeName, setTypeName] = useState(row?.type ?? types[0].type);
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
