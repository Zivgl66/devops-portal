import clsx from "clsx";
import { ArrowLeft, ArrowRight, Paperclip, X } from "lucide-react";
import { useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";

import { useApi } from "../auth/useMe";
import { FormRenderer } from "../components/FormRenderer";
import {
  KnownFixesPanel,
  useAssistantStatus,
  useKnownFixes,
  type FixDecision,
} from "../components/KnownFixes";
import {
  Button,
  Card,
  ErrorBanner,
  Field,
  Input,
  PageHeader,
  Select,
  Spinner,
  Textarea,
  TypeIcon,
} from "../components/ui";
import { ApiError, jsonBody } from "../lib/api";
import type { TicketDraft } from "../lib/assistant";
import { useServices, useTicketTypes, useTicketUpdated } from "../lib/queries";
import { PRIORITY_META, TONE_CLASSES, formatBytes } from "../lib/tickets";
import type { FieldValues, Priority, TicketDetail, TicketType } from "../lib/types";

export function NewRequestPage() {
  const [params] = useSearchParams();
  const types = useTicketTypes();
  const selected = types.data?.find((t) => t.key === params.get("type"));

  if (types.isPending) return <Spinner />;
  if (types.isError) return <ErrorBanner>{types.error.message}</ErrorBanner>;
  return selected ? <RequestForm key={selected.key} type={selected} /> : <TypePicker types={types.data} />;
}

function TypePicker({ types }: { types: TicketType[] }) {
  return (
    <>
      <PageHeader title="New request" subtitle="What kind of help do you need?" />
      <div className="grid gap-4 sm:grid-cols-2">
        {types.map((t) => (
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
    </>
  );
}

const PRIORITIES: Priority[] = ["P1", "P2", "P3", "P4"];

function RequestForm({ type }: { type: TicketType }) {
  const api = useApi();
  const navigate = useNavigate();
  const ticketUpdated = useTicketUpdated();
  const services = useServices();
  const fileInput = useRef<HTMLInputElement>(null);
  // a draft from the chat widget ("Turn into a ticket") prefills the form
  const draft = (useLocation().state as { draft?: TicketDraft } | null)?.draft;

  const [title, setTitle] = useState(draft?.title ?? "");
  const [description, setDescription] = useState(draft?.description ?? "");
  const [priority, setPriority] = useState<Priority>(draft?.priority ?? "P3");
  const [serviceId, setServiceId] = useState("");
  const [values, setValues] = useState<FieldValues>({});
  const [files, setFiles] = useState<File[]>([]);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [failure, setFailure] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const totalSize = useMemo(() => files.reduce((n, f) => n + f.size, 0), [files]);

  const status = useAssistantStatus().data;
  const [decision, setDecision] = useState<FixDecision>(null);
  const fixes = useKnownFixes(title, description, type.key, Boolean(status?.suggestions) && !decision);
  const [shown, setShown] = useState(fixes.data);
  if (fixes.data && fixes.data !== shown) setShown(fixes.data);
  const suggestionId = shown?.suggestion_id ?? null;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setErrors({});
    setFailure(null);
    setBusy("Sending your request…");
    let ticket: TicketDetail;
    try {
      ticket = await api<TicketDetail>(
        "/api/tickets",
        jsonBody({
          type: type.key,
          title,
          description,
          priority,
          service_id: serviceId || null,
          fields: values,
          suggestion_id: decision?.kind === "solved" ? null : suggestionId,
        }),
      );
    } catch (err) {
      setBusy(null);
      if (err instanceof ApiError) {
        setErrors(err.fields);
        setFailure(err.message);
      } else {
        setFailure("Something went wrong. Please try again.");
      }
      return;
    }

    // The ticket exists now; attach files one by one and report any that fail.
    const failed: string[] = [];
    for (const [i, file] of files.entries()) {
      setBusy(`Uploading ${file.name} (${i + 1}/${files.length})…`);
      const form = new FormData();
      form.append("file", file);
      try {
        ticket = await api<TicketDetail>(`/api/tickets/${ticket.key}/attachments`, {
          method: "POST",
          body: form,
        });
      } catch (err) {
        failed.push(`${file.name}: ${err instanceof Error ? err.message : "upload failed"}`);
      }
    }
    ticketUpdated(ticket);
    navigate(`/tickets/${ticket.key}`, {
      state: failed.length ? { uploadErrors: failed } : { created: true },
    });
  }

  return (
    <>
      <Link
        to="/requests/new"
        className="mb-3 inline-flex items-center gap-1 text-sm text-slate-500 hover:text-slate-800"
      >
        <ArrowLeft className="size-4" aria-hidden /> All request types
      </Link>
      <PageHeader
        title={
          <span className="flex items-center gap-3">
            <TypeIcon icon={type.icon} color={type.color} />
            {type.name}
          </span>
        }
        subtitle={type.description}
      />

      <form onSubmit={submit} noValidate className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          {failure && <ErrorBanner>{failure}</ErrorBanner>}
          <Card className="space-y-5 p-5 sm:p-6">
            <Field label="Title" required error={errors.title} help="One line that sums it up.">
              {(a11y) => (
                <Input
                  {...a11y}
                  value={title}
                  maxLength={200}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder="e.g. Staging deploys hang at the migration step"
                />
              )}
            </Field>
            <Field label="Description" error={errors.description}>
              {(a11y) => (
                <Textarea
                  {...a11y}
                  rows={5}
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="Anything that helps us understand the request."
                />
              )}
            </Field>
          </Card>

          {shown && <KnownFixesPanel result={shown} decision={decision} onDecide={setDecision} />}

          {type.fields.length > 0 && (
            <Card className="p-5 sm:p-6">
              <FormRenderer
                fields={type.fields}
                values={values}
                errors={errors}
                onChange={(key, value) => setValues((v) => ({ ...v, [key]: value }))}
              />
            </Card>
          )}

          <Card className="p-5 sm:p-6">
            <div className="flex items-center justify-between">
              <div>
                <h2 className="text-sm font-medium text-slate-800">Attachments</h2>
                <p className="text-xs text-slate-500">
                  Screenshots, logs, exports: up to 25 MB each.
                </p>
              </div>
              <Button variant="secondary" size="sm" onClick={() => fileInput.current?.click()}>
                <Paperclip className="size-4" aria-hidden /> Add files
              </Button>
              <input
                ref={fileInput}
                type="file"
                multiple
                hidden
                onChange={(e) => {
                  const picked = Array.from(e.target.files ?? []);
                  setFiles((f) => [...f, ...picked]);
                  e.target.value = "";
                }}
              />
            </div>
            {files.length > 0 && (
              <ul className="mt-4 divide-y divide-slate-100 rounded-lg ring-1 ring-slate-200">
                {files.map((file, i) => (
                  <li key={`${file.name}-${i}`} className="flex items-center gap-3 px-3 py-2 text-sm">
                    <Paperclip className="size-4 text-slate-400" aria-hidden />
                    <span className="min-w-0 flex-1 truncate">{file.name}</span>
                    <span className="text-xs text-slate-500">{formatBytes(file.size)}</span>
                    <button
                      type="button"
                      onClick={() => setFiles((f) => f.filter((_, j) => j !== i))}
                      className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                      aria-label={`Remove ${file.name}`}
                    >
                      <X className="size-4" aria-hidden />
                    </button>
                  </li>
                ))}
                <li className="px-3 py-1.5 text-right text-xs text-slate-500">
                  {files.length} file{files.length > 1 && "s"} · {formatBytes(totalSize)}
                </li>
              </ul>
            )}
          </Card>
        </div>

        <div className="space-y-6">
          <Card className="p-5">
            <fieldset>
              <legend className="mb-2 text-sm font-medium text-slate-800">How urgent is it?</legend>
              <div className="space-y-2">
                {PRIORITIES.map((p) => (
                  <label
                    key={p}
                    className={clsx(
                      "flex cursor-pointer gap-3 rounded-lg p-3 ring-1 ring-inset transition-colors",
                      priority === p
                        ? "bg-brand-50/60 ring-brand-400"
                        : "ring-slate-200 hover:bg-slate-50",
                    )}
                  >
                    <input
                      type="radio"
                      name="priority"
                      value={p}
                      checked={priority === p}
                      onChange={() => setPriority(p)}
                      className="mt-0.5 size-4 text-brand-700 focus:ring-brand-600"
                    />
                    <span className="text-sm">
                      <span className="flex items-center gap-2 font-medium text-slate-900">
                        {PRIORITY_META[p].label}
                        <span
                          className={clsx(
                            "rounded px-1 text-[10px] font-semibold ring-1 ring-inset",
                            TONE_CLASSES[PRIORITY_META[p].tone],
                          )}
                        >
                          {p}
                        </span>
                      </span>
                      <span className="block text-xs text-slate-500">{PRIORITY_META[p].hint}</span>
                    </span>
                  </label>
                ))}
              </div>
              <p className="mt-2 text-xs text-slate-500">The DevOps team may adjust this.</p>
            </fieldset>
          </Card>

          {services.data && services.data.length > 0 && (
            <Card className="p-5">
              <Field label="Service" error={errors.service_id} help="Which system is this about?">
                {(a11y) => (
                  <Select {...a11y} value={serviceId} onChange={(e) => setServiceId(e.target.value)}>
                    <option value="">Not sure / not listed</option>
                    {services.data.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
            </Card>
          )}

          <div className="space-y-2">
            <Button type="submit" className="w-full py-2.5" busy={busy !== null}>
              Send request
            </Button>
            {busy && <p className="text-center text-xs text-slate-500">{busy}</p>}
          </div>
        </div>
      </form>
    </>
  );
}
