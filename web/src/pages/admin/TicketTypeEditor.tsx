import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { ArrowDown, ArrowLeft, ArrowUp, ChevronDown, Plus, Trash2, X } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { useApi, useMe } from "../../auth/useMe";
import { FormRenderer } from "../../components/FormRenderer";
import {
  Badge,
  Button,
  Card,
  CardHeader,
  ErrorBanner,
  Field,
  Input,
  PageHeader,
  Select,
  Spinner,
  Textarea,
  TypeIcon,
} from "../../components/ui";
import { ApiError, jsonBody } from "../../lib/api";
import { useUserSearch } from "../../lib/queries";
import { TONE_CLASSES, TYPE_COLORS, TYPE_ICONS, formatDateTime, typeTone } from "../../lib/tickets";
import type { FieldDef, FieldType, FieldValues, TicketTypeAdmin } from "../../lib/types";

const FIELD_TYPES: { value: FieldType; label: string }[] = [
  { value: "text", label: "Short text" },
  { value: "textarea", label: "Long text" },
  { value: "select", label: "Dropdown (pick one)" },
  { value: "multiselect", label: "Checklist (pick several)" },
  { value: "number", label: "Number" },
  { value: "date", label: "Date" },
  { value: "checkbox", label: "Yes / no checkbox" },
  { value: "url", label: "Link" },
];
const HAS_OPTIONS: FieldType[] = ["select", "multiselect"];
const HAS_PLACEHOLDER: FieldType[] = ["text", "textarea", "number", "url"];
const RESERVED = new Set(["title", "description", "priority", "service", "service_id", "type"]);

export function slug(text: string, sep = "_"): string {
  const s = text
    .toLowerCase()
    .normalize("NFKD")
    .replace(/[^a-z0-9]+/g, sep)
    .replace(new RegExp(`^${sep}+|${sep}+$`, "g"), "")
    .slice(0, 39);
  return /^[a-z]/.test(s) ? s : `f${sep}${s}`.slice(0, 39);
}

/** Trim a field to what the API stores (drop empty optional bits). */
function clean(field: FieldDef): FieldDef {
  const out: FieldDef = { key: field.key, label: field.label, type: field.type };
  if (field.required) out.required = true;
  if (field.help?.trim()) out.help = field.help.trim();
  if (field.placeholder?.trim() && HAS_PLACEHOLDER.includes(field.type)) out.placeholder = field.placeholder.trim();
  if (HAS_OPTIONS.includes(field.type)) out.options = field.options ?? [];
  if (field.show_if) out.show_if = field.show_if;
  return out;
}

const sameForm = (a: FieldDef[], b: FieldDef[]) => JSON.stringify(a.map(clean)) === JSON.stringify(b.map(clean));

export function TicketTypeEditorPage() {
  const { id = "new" } = useParams();
  const api = useApi();
  const existing = useQuery({
    queryKey: ["admin", "ticket-type", id],
    queryFn: () => api<TicketTypeAdmin>(`/api/admin/ticket-types/${id}`),
    enabled: id !== "new",
  });
  if (id !== "new" && existing.isPending) return <Spinner />;
  if (existing.isError) return <ErrorBanner>{existing.error.message}</ErrorBanner>;
  return <Editor key={existing.data?.form_version ?? "new"} type={existing.data ?? null} />;
}

function Editor({ type }: { type: TicketTypeAdmin | null }) {
  const api = useApi();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const team = useUserSearch("", "team");

  const [name, setName] = useState(type?.name ?? "");
  const [key, setKey] = useState(type?.key ?? "");
  const [keyTouched, setKeyTouched] = useState(false);
  const [description, setDescription] = useState(type?.description ?? "");
  const [icon, setIcon] = useState(type?.icon ?? "ticket");
  const [color, setColor] = useState(type?.color ?? "slate");
  const [assignee, setAssignee] = useState(type?.default_assignee?.id ?? "");
  const [active, setActive] = useState(type?.is_active ?? true);
  const [jiraProject, setJiraProject] = useState(type?.jira_project_key ?? "");
  const [jiraIssueType, setJiraIssueType] = useState(type?.jira_issue_type ?? "");
  const [autoRun, setAutoRun] = useState(type?.agent_auto_run ?? false);
  const me = useMe();
  const [fields, setFields] = useState<FieldDef[]>(type?.fields ?? []);
  const [open, setOpen] = useState<number | null>(null);
  const [preview, setPreview] = useState<FieldValues>({});

  const refresh = (t: TicketTypeAdmin) => {
    queryClient.setQueryData(["admin", "ticket-type", t.id], t);
    void queryClient.invalidateQueries({ queryKey: ["admin", "ticket-types"] });
    void queryClient.invalidateQueries({ queryKey: ["ticket-types"] });
  };

  const create = useMutation({
    mutationFn: () =>
      api<TicketTypeAdmin>(
        "/api/admin/ticket-types",
        jsonBody({ key, name, description, icon, color, form: { fields: fields.map(clean) } }),
      ),
    onSuccess: (t) => {
      refresh(t);
      navigate(`/admin/ticket-types/${t.id}`, { replace: true });
    },
  });
  const saveSettings = useMutation({
    mutationFn: () =>
      api<TicketTypeAdmin>(`/api/admin/ticket-types/${type!.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          name,
          description,
          icon,
          color,
          is_active: active,
          default_assignee_id: assignee || null,
          jira_project_key: jiraProject || null,
          jira_issue_type: jiraIssueType || null,
          agent_auto_run: autoRun,
        }),
      }),
    onSuccess: refresh,
  });
  const publish = useMutation({
    mutationFn: () =>
      api<TicketTypeAdmin>(`/api/admin/ticket-types/${type!.id}/form`, {
        method: "PUT",
        body: JSON.stringify({ fields: fields.map(clean) }),
      }),
    onSuccess: refresh,
  });

  const settingsDirty =
    type !== null &&
    (name !== type.name ||
      description !== type.description ||
      icon !== type.icon ||
      color !== type.color ||
      active !== type.is_active ||
      assignee !== (type.default_assignee?.id ?? "") ||
      jiraProject !== (type.jira_project_key ?? "") ||
      jiraIssueType !== (type.jira_issue_type ?? "") ||
      autoRun !== type.agent_auto_run);
  const formDirty = type !== null && !sameForm(fields, type.fields);
  const error = (create.error ?? saveSettings.error ?? publish.error) as ApiError | null;

  function updateField(i: number, next: FieldDef) {
    setFields((all) =>
      all.map((f, j) => {
        if (j === i) return next;
        // keep "show only if" conditions pointing at a renamed field
        if (f.show_if?.field === all[i].key && next.key !== all[i].key) {
          return { ...f, show_if: { ...f.show_if, field: next.key } };
        }
        return f;
      }),
    );
  }

  function move(i: number, by: number) {
    const j = i + by;
    if (j < 0 || j >= fields.length) return;
    const next = [...fields];
    [next[i], next[j]] = [next[j], next[i]];
    setFields(next);
    setOpen(j);
  }

  function addField() {
    let n = fields.length + 1;
    while (fields.some((f) => f.key === `field_${n}`)) n++;
    setFields([...fields, { key: `field_${n}`, label: `New field ${n}`, type: "text" }]);
    setOpen(fields.length);
  }

  return (
    <>
      <Link
        to="/admin/ticket-types"
        className="mb-3 inline-flex items-center gap-1 text-sm text-slate-500 hover:text-slate-800"
      >
        <ArrowLeft className="size-4" aria-hidden /> Ticket types
      </Link>
      <PageHeader
        title={type ? type.name : "New ticket type"}
        subtitle={
          type ? (
            <>
              Form version {type.form_version} · {type.ticket_count} ticket{type.ticket_count === 1 ? "" : "s"}
            </>
          ) : (
            "Set it up, build its form, and create it."
          )
        }
        actions={
          type ? (
            <Button disabled={!formDirty} busy={publish.isPending} onClick={() => publish.mutate()}>
              {formDirty ? `Publish form v${type.form_version + 1}` : "Form published"}
            </Button>
          ) : (
            <Button disabled={!name.trim() || !key} busy={create.isPending} onClick={() => create.mutate()}>
              Create ticket type
            </Button>
          )
        }
      />
      {error && (
        <div className="mb-6">
          <ErrorBanner>
            {error.message}
            {Object.keys(error.fields).length > 0 && (
              <ul className="mt-1 list-disc pl-5">
                {Object.entries(error.fields).map(([k, v]) => (
                  <li key={k}>{v.replace(/^Value error, /, "")}</li>
                ))}
              </ul>
            )}
          </ErrorBanner>
        </div>
      )}

      <div className="grid gap-6 xl:grid-cols-5">
        <div className="space-y-6 xl:col-span-3">
          <Card>
            <CardHeader
              title="Settings"
              actions={
                type && (
                  <Button size="sm" disabled={!settingsDirty} busy={saveSettings.isPending} onClick={() => saveSettings.mutate()}>
                    Save settings
                  </Button>
                )
              }
            />
            <div className="grid gap-5 p-5 sm:grid-cols-2">
              <Field label="Name" required>
                {(a11y) => (
                  <Input
                    {...a11y}
                    value={name}
                    onChange={(e) => {
                      setName(e.target.value);
                      if (!type && !keyTouched) setKey(slug(e.target.value, "-"));
                    }}
                  />
                )}
              </Field>
              <Field label="Key" required help={type ? "Fixed once created." : "Used in links, e.g. ?type=database"}>
                {(a11y) => (
                  <Input
                    {...a11y}
                    value={key}
                    disabled={type !== null}
                    className="font-mono"
                    onChange={(e) => {
                      setKeyTouched(true);
                      setKey(e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, ""));
                    }}
                  />
                )}
              </Field>
              <div className="sm:col-span-2">
                <Field label="Description" help="Shown on the request type card.">
                  {(a11y) => <Input {...a11y} value={description} onChange={(e) => setDescription(e.target.value)} />}
                </Field>
              </div>
              <fieldset>
                <legend className="mb-1.5 text-sm font-medium text-slate-800">Icon</legend>
                <div className="flex flex-wrap gap-1.5">
                  {Object.entries(TYPE_ICONS).map(([k, Icon]) => (
                    <button
                      key={k}
                      type="button"
                      onClick={() => setIcon(k)}
                      aria-label={k}
                      aria-pressed={icon === k}
                      className={clsx(
                        "rounded-lg p-2 ring-1 ring-inset",
                        icon === k ? "bg-brand-50 text-brand-800 ring-brand-400" : "text-slate-500 ring-slate-200 hover:bg-slate-50",
                      )}
                    >
                      <Icon className="size-4" aria-hidden />
                    </button>
                  ))}
                </div>
              </fieldset>
              <fieldset>
                <legend className="mb-1.5 text-sm font-medium text-slate-800">Color</legend>
                <div className="flex flex-wrap gap-1.5">
                  {TYPE_COLORS.map((c) => (
                    <button
                      key={c}
                      type="button"
                      onClick={() => setColor(c)}
                      aria-label={c}
                      aria-pressed={color === c}
                      className={clsx(
                        "size-8 rounded-lg ring-1 ring-inset",
                        TONE_CLASSES[typeTone(c)],
                        color === c && "outline-2 outline-offset-2 outline-slate-700",
                      )}
                    />
                  ))}
                </div>
              </fieldset>
              {type && (
                <>
                  <Field label="Assign new tickets to" help="Optional. Otherwise they wait in the queue.">
                    {(a11y) => (
                      <Select {...a11y} value={assignee} onChange={(e) => setAssignee(e.target.value)}>
                        <option value="">Nobody (queue)</option>
                        {team.data?.map((u) => (
                          <option key={u.id} value={u.id}>
                            {u.name}
                          </option>
                        ))}
                      </Select>
                    )}
                  </Field>
                  <label className="flex items-center gap-2 self-end pb-2 text-sm text-slate-700">
                    <input
                      type="checkbox"
                      checked={active}
                      onChange={(e) => setActive(e.target.checked)}
                      className="size-4 rounded border-slate-300 text-brand-700"
                    />
                    Offered on the New request page
                  </label>
                  <label className="flex items-start gap-2 text-sm text-slate-700 sm:col-span-2">
                    <input
                      type="checkbox"
                      checked={autoRun}
                      onChange={(e) => setAutoRun(e.target.checked)}
                      className="mt-0.5 size-4 rounded border-slate-300 text-brand-700"
                    />
                    <span>
                      Run the diagnosis agent on new tickets
                      <span className="block text-xs text-slate-500">
                        Only when the ticket's service says where it runs (Admin › Services). Read-only;
                        the result is an internal note.
                      </span>
                    </span>
                  </label>
                  {me.features.jira && (
                    <>
                      <Field label="Jira project" help="Default for 'Create Jira issue' on this type.">
                        {(a11y) => (
                          <Input
                            {...a11y}
                            className="font-mono uppercase"
                            value={jiraProject}
                            placeholder="Global default"
                            onChange={(e) => setJiraProject(e.target.value.toUpperCase())}
                          />
                        )}
                      </Field>
                      <Field label="Jira issue type">
                        {(a11y) => (
                          <Input
                            {...a11y}
                            value={jiraIssueType}
                            placeholder="Global default"
                            onChange={(e) => setJiraIssueType(e.target.value)}
                          />
                        )}
                      </Field>
                    </>
                  )}
                </>
              )}
            </div>
          </Card>

          <Card>
            <CardHeader
              title={
                <span className="flex items-center gap-2">
                  Form fields
                  {formDirty && <Badge tone="amber">Unpublished changes</Badge>}
                </span>
              }
              actions={
                <Button size="sm" variant="secondary" onClick={addField}>
                  <Plus className="size-3.5" aria-hidden /> Add field
                </Button>
              }
            />
            <p className="border-b border-slate-100 px-5 py-2.5 text-xs text-slate-500">
              Every ticket also has a title, description, priority and service. Add the questions specific to this type.
            </p>
            {fields.length === 0 ? (
              <p className="px-5 py-6 text-center text-sm text-slate-500">No extra fields yet.</p>
            ) : (
              <ol className="divide-y divide-slate-100">
                {fields.map((f, i) => (
                  <li key={i}>
                    <div className="flex items-center gap-2 px-5 py-2.5">
                      <button
                        type="button"
                        onClick={() => setOpen(open === i ? null : i)}
                        className="flex min-w-0 flex-1 items-center gap-2 text-left"
                        aria-expanded={open === i}
                      >
                        <ChevronDown
                          className={clsx("size-4 shrink-0 text-slate-400 transition", open === i && "rotate-180")}
                          aria-hidden
                        />
                        <span className="truncate text-sm font-medium text-slate-900">{f.label}</span>
                        {f.required && <span className="text-rose-600">*</span>}
                        <Badge>{FIELD_TYPES.find((t) => t.value === f.type)?.label}</Badge>
                        {f.show_if && <Badge tone="violet">conditional</Badge>}
                      </button>
                      <IconButton label="Move up" onClick={() => move(i, -1)} disabled={i === 0}>
                        <ArrowUp className="size-4" aria-hidden />
                      </IconButton>
                      <IconButton label="Move down" onClick={() => move(i, 1)} disabled={i === fields.length - 1}>
                        <ArrowDown className="size-4" aria-hidden />
                      </IconButton>
                      <IconButton
                        label={`Delete ${f.label}`}
                        onClick={() => {
                          setFields(
                            fields
                              .filter((_, j) => j !== i)
                              .map((other) => (other.show_if?.field === f.key ? { ...other, show_if: null } : other)),
                          );
                          setOpen(null);
                        }}
                      >
                        <Trash2 className="size-4" aria-hidden />
                      </IconButton>
                    </div>
                    {open === i && (
                      <FieldEditor
                        field={f}
                        earlier={fields.slice(0, i)}
                        all={fields}
                        published={type?.fields.find((p) => p.key === f.key)}
                        onChange={(next) => updateField(i, next)}
                      />
                    )}
                  </li>
                ))}
              </ol>
            )}
          </Card>

          {type && type.versions.length > 0 && (
            <Card>
              <CardHeader title="Form history" />
              <ul className="divide-y divide-slate-100 text-sm">
                {type.versions.map((v) => (
                  <li key={v.version} className="flex justify-between px-5 py-2.5">
                    <span>
                      <span className="font-medium text-slate-900">v{v.version}</span>{" "}
                      <span className="text-slate-500">
                        · {v.field_count} fields{v.created_by ? ` · ${v.created_by.name}` : " · built in"}
                      </span>
                    </span>
                    <span className="text-slate-500">{formatDateTime(v.created_at)}</span>
                  </li>
                ))}
              </ul>
            </Card>
          )}
        </div>

        <div className="xl:col-span-2">
          <div className="sticky top-6">
            <Card>
              <CardHeader title="Preview" actions={<Badge>What requesters see</Badge>} />
              <div className="space-y-5 p-5">
                <div className="flex items-center gap-3">
                  <TypeIcon icon={icon} color={color} />
                  <div>
                    <div className="text-sm font-semibold text-slate-900">{name || "Untitled type"}</div>
                    <div className="text-xs text-slate-500">{description}</div>
                  </div>
                </div>
                <Field label="Title" required>
                  {(a11y) => <Input {...a11y} disabled placeholder="One line that sums it up" />}
                </Field>
                <Field label="Description">{(a11y) => <Textarea {...a11y} disabled rows={2} />}</Field>
                <FormRenderer
                  fields={fields.map(clean)}
                  values={preview}
                  onChange={(k, v) => setPreview((p) => ({ ...p, [k]: v }))}
                />
              </div>
            </Card>
          </div>
        </div>
      </div>
    </>
  );
}

function IconButton({
  label,
  onClick,
  disabled,
  children,
}: {
  label: string;
  onClick: () => void;
  disabled?: boolean;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      title={label}
      className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 disabled:opacity-30"
    >
      {children}
    </button>
  );
}

function FieldEditor({
  field,
  earlier,
  all,
  published,
  onChange,
}: {
  field: FieldDef;
  earlier: FieldDef[];
  all: FieldDef[];
  published?: FieldDef;
  onChange: (f: FieldDef) => void;
}) {
  // Values already published are stored on tickets, so only new options follow their label.
  const publishedValues = new Set(published?.options?.map((o) => o.value) ?? []);
  const [keyTouched, setKeyTouched] = useState(!/^field_\d+$/.test(field.key));
  const conditionSources = earlier.filter((f) => [...HAS_OPTIONS, "checkbox"].includes(f.type));
  const source = conditionSources.find((f) => f.key === field.show_if?.field);
  const keyClash = all.some((f) => f !== field && f.key === field.key);
  const keyError = keyClash
    ? "Another field uses this key"
    : RESERVED.has(field.key)
      ? "That name is built in"
      : !/^[a-z][a-z0-9_]{0,39}$/.test(field.key)
        ? "Lowercase letters, digits and _ only, starting with a letter"
        : undefined;

  const set = (patch: Partial<FieldDef>) => onChange({ ...field, ...patch });

  return (
    <div className="grid gap-4 bg-slate-50/70 px-5 py-4 sm:grid-cols-2">
      <Field label="Label" required>
        {(a11y) => (
          <Input
            {...a11y}
            value={field.label}
            onChange={(e) => set({ label: e.target.value, ...(keyTouched ? {} : { key: slug(e.target.value) }) })}
          />
        )}
      </Field>
      <Field label="Key" error={keyError} help="Stored with each ticket.">
        {(a11y) => (
          <Input
            {...a11y}
            className="font-mono"
            value={field.key}
            onChange={(e) => {
              setKeyTouched(true);
              set({ key: e.target.value });
            }}
          />
        )}
      </Field>
      <Field label="Type">
        {(a11y) => (
          <Select
            {...a11y}
            value={field.type}
            onChange={(e) => {
              const type = e.target.value as FieldType;
              set({ type, options: HAS_OPTIONS.includes(type) ? (field.options ?? []) : undefined });
            }}
          >
            {FIELD_TYPES.map((t) => (
              <option key={t.value} value={t.value}>
                {t.label}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <label className="flex items-center gap-2 self-end pb-2 text-sm text-slate-700">
        <input
          type="checkbox"
          checked={field.required ?? false}
          onChange={(e) => set({ required: e.target.checked })}
          className="size-4 rounded border-slate-300 text-brand-700"
        />
        Required{field.type === "checkbox" && " (must be ticked)"}
      </label>
      <Field label="Help text">
        {(a11y) => <Input {...a11y} value={field.help ?? ""} onChange={(e) => set({ help: e.target.value })} />}
      </Field>
      {HAS_PLACEHOLDER.includes(field.type) && (
        <Field label="Placeholder">
          {(a11y) => (
            <Input {...a11y} value={field.placeholder ?? ""} onChange={(e) => set({ placeholder: e.target.value })} />
          )}
        </Field>
      )}

      {HAS_OPTIONS.includes(field.type) && (
        <div className="sm:col-span-2">
          <div className="mb-1.5 text-sm font-medium text-slate-800">Options</div>
          <ul className="space-y-2">
            {(field.options ?? []).map((o, i) => (
              <li key={i} className="flex items-center gap-2">
                <Input
                  aria-label={`Option ${i + 1}`}
                  value={o.label}
                  onChange={(e) => {
                    const options = [...(field.options ?? [])];
                    const oldValue = options[i].value;
                    const auto = !publishedValues.has(oldValue);
                    options[i] = { label: e.target.value, value: auto ? slug(e.target.value, "-") : oldValue };
                    set({ options });
                  }}
                />
                <span className="hidden w-32 truncate font-mono text-xs text-slate-400 sm:block">{o.value}</span>
                <IconButton
                  label={`Remove option ${o.label}`}
                  onClick={() => set({ options: (field.options ?? []).filter((_, j) => j !== i) })}
                >
                  <X className="size-4" aria-hidden />
                </IconButton>
              </li>
            ))}
          </ul>
          <Button
            size="sm"
            variant="ghost"
            className="mt-2"
            onClick={() => {
              const n = (field.options?.length ?? 0) + 1;
              set({ options: [...(field.options ?? []), { label: `Option ${n}`, value: `option-${n}` }] });
            }}
          >
            <Plus className="size-3.5" aria-hidden /> Add option
          </Button>
        </div>
      )}

      <div className="sm:col-span-2">
        <div className="mb-1.5 text-sm font-medium text-slate-800">Show only if</div>
        {conditionSources.length === 0 ? (
          <p className="text-xs text-slate-500">
            Put a dropdown, checklist or checkbox above this field to show it conditionally.
          </p>
        ) : (
          <div className="flex flex-wrap gap-2">
            <Select
              aria-label="Condition field"
              className="w-auto"
              value={field.show_if?.field ?? ""}
              onChange={(e) => {
                const src = conditionSources.find((f) => f.key === e.target.value);
                if (!src) return set({ show_if: null });
                set({
                  show_if: { field: src.key, equals: src.type === "checkbox" ? true : (src.options?.[0]?.value ?? "") },
                });
              }}
            >
              <option value="">Always show</option>
              {conditionSources.map((f) => (
                <option key={f.key} value={f.key}>
                  {f.label}
                </option>
              ))}
            </Select>
            {source && field.show_if && (
              <Select
                aria-label="Condition value"
                className="w-auto"
                value={String(field.show_if.equals)}
                onChange={(e) =>
                  set({
                    show_if: {
                      field: source.key,
                      equals: source.type === "checkbox" ? e.target.value === "true" : e.target.value,
                    },
                  })
                }
              >
                {source.type === "checkbox" ? (
                  <>
                    <option value="true">is ticked</option>
                    <option value="false">is not ticked</option>
                  </>
                ) : (
                  source.options?.map((o) => (
                    <option key={o.value} value={o.value}>
                      {source.type === "multiselect" ? "includes" : "is"} {o.label}
                    </option>
                  ))
                )}
              </Select>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
