import clsx from "clsx";
import {
  ArrowLeft,
  CircleCheck,
  Download,
  ExternalLink,
  RefreshCw,
  Unlink,
  Eye,
  EyeOff,
  FileText,
  Lock,
  Paperclip,
  Plus,
  Trash2,
  X,
} from "lucide-react";
import { useRef, useState, type ReactNode } from "react";
import { Link, useLocation, useParams } from "react-router";

import { useAuth } from "../auth/AuthContext";
import { SlaCard } from "../components/Sla";
import { useApi, useMe } from "../auth/useMe";
import { DiagnosisCard } from "../components/DiagnosisCard";
import { KnowledgeCard } from "../components/KnowledgeCard";
import {
  Avatar,
  Badge,
  Button,
  Card,
  CardHeader,
  Dialog,
  ErrorBanner,
  Field,
  Input,
  PriorityBadge,
  Select,
  Spinner,
  StatusBadge,
  Textarea,
  TypeChip,
} from "../components/ui";
import { ApiError, apiBlob, jsonBody } from "../lib/api";
import {
  useResolutionCategories,
  useServices,
  useTicket,
  useTicketUpdated,
  useUserSearch,
} from "../lib/queries";
import {
  PRIORITY_META,
  STATUS_META,
  displayValue,
  formatBytes,
  formatDateTime,
  isVisible,
  timeAgo,
} from "../lib/tickets";
import type { ActivityItem, Priority, Status, TicketDetail } from "../lib/types";

export function TicketPage() {
  const { key = "" } = useParams();
  const location = useLocation();
  const ticket = useTicket(key);
  const state = location.state as { created?: boolean; uploadErrors?: string[] } | null;

  if (ticket.isPending) return <Spinner />;
  if (ticket.isError) {
    return ticket.error instanceof ApiError && ticket.error.status === 404 ? (
      <Card className="p-8 text-center">
        <h1 className="text-base font-semibold">Ticket not found</h1>
        <p className="mt-1 text-sm text-slate-600">
          It doesn't exist, or it belongs to another team.
        </p>
        <Link to="/tickets" className="mt-3 inline-block text-sm font-medium text-brand-700 hover:underline">
          Back to my tickets
        </Link>
      </Card>
    ) : (
      <ErrorBanner>{ticket.error.message}</ErrorBanner>
    );
  }
  return <TicketView ticket={ticket.data} created={state?.created} uploadErrors={state?.uploadErrors} />;
}

/** Runs a ticket API call, stores the fresh ticket, and exposes busy/error state. */
function useTicketAction(ticket: TicketDetail) {
  const api = useApi();
  const updated = useTicketUpdated();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  async function run(name: string, path: string, init: RequestInit): Promise<boolean> {
    setBusy(name);
    setError(null);
    try {
      updated(await api<TicketDetail>(`/api/tickets/${ticket.key}${path}`, init));
      return true;
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(0, "Something went wrong"));
      return false;
    } finally {
      setBusy(null);
    }
  }
  return { run, busy, error, clearError: () => setError(null) };
}

type Action = ReturnType<typeof useTicketAction>;

function TicketView({
  ticket,
  created,
  uploadErrors,
}: {
  ticket: TicketDetail;
  created?: boolean;
  uploadErrors?: string[];
}) {
  const action = useTicketAction(ticket);
  const p = ticket.permissions;

  return (
    <>
      <Link
        to={p.is_team ? "/queue" : "/tickets"}
        className="mb-3 inline-flex items-center gap-1 text-sm text-slate-500 hover:text-slate-800"
      >
        <ArrowLeft className="size-4" aria-hidden /> {p.is_team ? "Queue" : "My tickets"}
      </Link>

      {created && (
        <div className="mb-4 flex items-center gap-2 rounded-lg bg-emerald-50 px-3.5 py-2.5 text-sm text-emerald-800 ring-1 ring-emerald-200 ring-inset">
          <CircleCheck className="size-4" aria-hidden />
          Request sent. The DevOps team has been told, and you'll see updates here.
        </div>
      )}
      {uploadErrors && uploadErrors.length > 0 && (
        <div className="mb-4">
          <ErrorBanner>
            The ticket was created, but some files didn't upload:
            <ul className="mt-1 list-disc pl-5">
              {uploadErrors.map((e) => (
                <li key={e}>{e}</li>
              ))}
            </ul>
          </ErrorBanner>
        </div>
      )}

      <div className="mb-6">
        <div className="mb-2 flex flex-wrap items-center gap-2 text-sm text-slate-500">
          <span className="font-mono">{ticket.key}</span>
          <TypeChip type={ticket.type} />
        </div>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900">{ticket.title}</h1>
        <div className="mt-2 flex flex-wrap items-center gap-2 text-sm text-slate-500">
          <StatusBadge status={ticket.status} />
          <PriorityBadge priority={ticket.priority} />
          <span>
            opened by <span className="text-slate-700">{ticket.requester.name}</span>{" "}
            <time dateTime={ticket.created_at} title={formatDateTime(ticket.created_at)}>
              {timeAgo(ticket.created_at)}
            </time>
          </span>
        </div>
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="min-w-0 space-y-6 lg:col-span-2">
          <DetailsCard ticket={ticket} />
          {p.is_team && <DiagnosisCard ticketKey={ticket.key} />}
          {ticket.resolution && <ResolutionCard ticket={ticket} />}
          {p.is_team && (ticket.status === "resolved" || ticket.status === "closed") && (
            <KnowledgeCard ticketKey={ticket.key} />
          )}
          <AttachmentsCard ticket={ticket} action={action} />
          <Activity ticket={ticket} action={action} />
          <Composer ticket={ticket} action={action} />
        </div>
        <aside className="space-y-6">
          {action.error && !action.error.fields.comment && <ErrorBanner>{action.error.message}</ErrorBanner>}
          <StatusCard ticket={ticket} action={action} />
          <SlaCard ticket={ticket} />
          <PeopleCard ticket={ticket} action={action} />
          <JiraCard ticket={ticket} action={action} />
          <PropertiesCard ticket={ticket} action={action} />
        </aside>
      </div>
    </>
  );
}

// --- main column -------------------------------------------------------------------------

function DetailsCard({ ticket }: { ticket: TicketDetail }) {
  const shown = ticket.form.filter(
    (f) => isVisible(f, ticket.fields) && displayValue(f, ticket.fields[f.key]) !== "",
  );
  return (
    <Card>
      <div className="p-5 sm:p-6">
        {ticket.description ? (
          <p className="text-sm leading-relaxed whitespace-pre-wrap text-slate-800">{ticket.description}</p>
        ) : (
          <p className="text-sm text-slate-400 italic">No description.</p>
        )}
      </div>
      {shown.length > 0 && (
        <dl className="grid gap-x-6 gap-y-4 border-t border-slate-100 p-5 sm:grid-cols-2 sm:p-6">
          {shown.map((f) => {
            const value = ticket.fields[f.key];
            const wide = f.type === "textarea";
            return (
              <div key={f.key} className={wide ? "sm:col-span-2" : undefined}>
                <dt className="text-xs font-medium tracking-wide text-slate-500 uppercase">{f.label}</dt>
                <dd className="mt-1 text-sm whitespace-pre-wrap text-slate-900">
                  {f.type === "url" ? (
                    <a
                      href={String(value)}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="break-all text-brand-700 hover:underline"
                    >
                      {String(value)}
                    </a>
                  ) : (
                    displayValue(f, value)
                  )}
                </dd>
              </div>
            );
          })}
        </dl>
      )}
    </Card>
  );
}

function ResolutionCard({ ticket }: { ticket: TicketDetail }) {
  const r = ticket.resolution!;
  return (
    <Card className="ring-emerald-200">
      <CardHeader
        title={
          <span className="flex items-center gap-2">
            <CircleCheck className="size-4 text-emerald-600" aria-hidden />
            Resolution
          </span>
        }
        actions={r.category && <Badge tone="emerald">{r.category.name}</Badge>}
      />
      <div className="space-y-3 p-5 text-sm">
        {r.notes && <p className="whitespace-pre-wrap text-slate-800">{r.notes}</p>}
        {r.root_cause && (
          <div className="rounded-lg bg-amber-50/70 p-3 ring-1 ring-amber-200 ring-inset">
            <div className="mb-1 flex items-center gap-1.5 text-xs font-medium text-amber-800">
              <Lock className="size-3" aria-hidden /> Root cause · internal
            </div>
            <p className="whitespace-pre-wrap text-slate-800">{r.root_cause}</p>
          </div>
        )}
        {!r.notes && !r.root_cause && <p className="text-slate-500">No notes.</p>}
      </div>
    </Card>
  );
}

/** A small bin that asks first: for something posted by mistake. */
function RemoveButton({
  label,
  path,
  action,
  children,
}: {
  label: string;
  path: string;
  action: Action;
  children: ReactNode;
}) {
  const [asking, setAsking] = useState(false);

  async function remove() {
    if (await action.run(path, path, { method: "DELETE" })) setAsking(false);
  }

  return (
    <>
      <button
        type="button"
        onClick={() => {
          action.clearError();
          setAsking(true);
        }}
        className="rounded-md p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-900"
        aria-label={label}
        title={label}
      >
        <Trash2 className="size-4" aria-hidden />
      </button>
      {asking && (
        <Dialog
          open
          title={`${label}?`}
          onClose={() => setAsking(false)}
          footer={
            <>
              <Button variant="secondary" onClick={() => setAsking(false)}>
                Cancel
              </Button>
              <Button variant="danger" busy={action.busy === path} onClick={() => void remove()}>
                Remove
              </Button>
            </>
          }
        >
          {action.error && <ErrorBanner>{action.error.message}</ErrorBanner>}
          <p className="text-sm text-slate-600">{children}</p>
        </Dialog>
      )}
    </>
  );
}

function AttachmentsCard({ ticket, action }: { ticket: TicketDetail; action: Action }) {
  const { getToken } = useAuth();
  const input = useRef<HTMLInputElement>(null);

  async function download(id: string, filename: string) {
    const blob = await apiBlob(getToken, `/api/attachments/${id}`);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
  }

  return (
    <Card>
      <CardHeader
        title={`Attachments${ticket.attachments.length ? ` (${ticket.attachments.length})` : ""}`}
        actions={
          <>
            <Button
              variant="secondary"
              size="sm"
              busy={action.busy === "upload"}
              onClick={() => input.current?.click()}
            >
              <Paperclip className="size-3.5" aria-hidden /> Attach
            </Button>
            <input
              ref={input}
              type="file"
              hidden
              onChange={(e) => {
                const file = e.target.files?.[0];
                e.target.value = "";
                if (!file) return;
                const form = new FormData();
                form.append("file", file);
                void action.run("upload", "/attachments", { method: "POST", body: form });
              }}
            />
          </>
        }
      />
      {ticket.attachments.length === 0 ? (
        <p className="px-5 py-4 text-sm text-slate-500">No files yet.</p>
      ) : (
        <ul className="divide-y divide-slate-100">
          {ticket.attachments.map((a) => (
            <li key={a.id} className="flex items-center gap-3 px-5 py-2.5 text-sm">
              <FileText className="size-4 shrink-0 text-slate-400" aria-hidden />
              <span className="min-w-0 flex-1 truncate text-slate-800">{a.filename}</span>
              <span className="hidden text-xs text-slate-500 sm:inline">
                {formatBytes(a.size)} · {a.uploaded_by?.name}
              </span>
              <button
                type="button"
                onClick={() => void download(a.id, a.filename)}
                className="rounded-md p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-900"
                aria-label={`Download ${a.filename}`}
              >
                <Download className="size-4" aria-hidden />
              </button>
              {a.can_remove && (
                <RemoveButton label={`Remove ${a.filename}`} path={`/attachments/${a.id}`} action={action}>
                  The file is deleted for everyone, and the timeline says that you removed it. If it had a password or
                  key in it, change that too: someone may have downloaded the file already.
                </RemoveButton>
              )}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function describeEvent(item: ActivityItem): ReactNode {
  const d = item.data ?? {};
  const who = item.actor?.name ?? "The portal";
  const status = (s: unknown) => STATUS_META[s as Status]?.label ?? String(s);
  const b = (text: unknown) => <span className="font-medium text-slate-700">{String(text)}</span>;

  switch (item.type) {
    case "created":
      return <>{b(who)} opened this ticket</>;
    case "status_changed":
      if (d.auto) return <>Moved to {b(status(d.to))} because the requester replied</>;
      if (d.to === "resolved")
        return <>{b(who)} resolved it{d.category ? <> as {b(d.category)}</> : null}</>;
      if (d.to === "duplicate") return <>{b(who)} marked it a duplicate of {b(d.duplicate_of)}</>;
      if (d.reopened) return <>{b(who)} reopened it</>;
      return <>{b(who)} moved it from {status(d.from)} to {b(status(d.to))}</>;
    case "assigned":
      if (d.auto) return <>Assigned to {b(d.to)} automatically</>;
      if (d.to && d.to === item.actor?.name) return <>{b(who)} took this ticket</>;
      if (d.to) return <>{b(who)} assigned it to {b(d.to)}</>;
      return <>{b(who)} unassigned {d.from ? b(d.from) : "it"}</>;
    case "priority_changed":
      return <>{b(who)} changed priority from {String(d.from)} to {b(d.to)}</>;
    case "service_changed":
      return d.to ? <>{b(who)} set the service to {b(d.to)}</> : <>{b(who)} removed the service</>;
    case "watcher_added":
      return <>{b(who)} added {b(d.user)} as a watcher</>;
    case "watcher_removed":
      return <>{b(who)} removed {b(d.user)} from watchers</>;
    case "attachment_added":
      return <>{b(who)} attached {b(d.filename)}</>;
    case "attachment_removed":
      return <>{b(who)} removed the file {b(d.filename)}</>;
    case "comment_removed": {
      const what = item.internal ? "an internal note" : "a comment";
      return <>{b(who)} removed {what}{d.author && d.author !== who ? <> by {b(d.author)}</> : null}</>;
    }
    case "root_cause":
      return <>{b(who)} recorded the root cause</>;
    case "sla_breached":
      return <>The {d.clock === "response" ? "first-response" : "resolution"} SLA was {b("breached")}</>;
    case "jira_linked":
      return d.created ? <>{b(who)} created Jira issue {b(d.key)}</> : <>{b(who)} linked Jira issue {b(d.key)}</>;
    case "ai_suggestion": {
      const titles = ((d.entries as { title: string }[] | undefined) ?? []).map((e) => e.title);
      return (
        <>
          {b(who)} saw known fixes first and still needed help{titles.length ? <>: {titles.join("; ")}</> : null}
        </>
      );
    }
    case "agent_action": {
      const verb: Record<string, string> = {
        proposed: "The diagnosis agent proposed",
        done: item.actor ? `${who} approved` : "The portal ran",
        failed: `${who} approved, but it failed:`,
        rejected: `${who} rejected`,
        undone: `${who} undid`,
      };
      return (
        <>
          {verb[String(d.status)] ?? `${who} updated`} change #{String(d.action)}: {b(d.summary)}
        </>
      );
    }
    case "jira_unlinked":
      return <>{b(who)} unlinked Jira issue {b(d.key)}</>;
    case "jira_status_changed":
      return (
        <>
          Jira {b(d.key)} moved from {String(d.from ?? "?")} to {b(d.to)}
        </>
      );
    default:
      return <>{b(who)} updated the ticket</>;
  }
}

function Activity({ ticket, action }: { ticket: TicketDetail; action: Action }) {
  return (
    <section aria-label="Activity">
      <h2 className="mb-3 text-sm font-semibold text-slate-900">Activity</h2>
      <ol className="relative space-y-4 before:absolute before:top-2 before:bottom-2 before:left-[17px] before:w-px before:bg-slate-200">
        {ticket.activity.map((item) =>
          item.kind === "comment" ? (
            <li key={`c-${item.id}`} className="relative flex gap-3">
              <Avatar name={item.actor?.name ?? "?"} />
              <div
                className={clsx(
                  "min-w-0 flex-1 rounded-xl p-4 shadow-sm ring-1",
                  item.internal ? "bg-amber-50/70 ring-amber-200" : "bg-white ring-slate-200",
                )}
              >
                <div className="mb-1.5 flex flex-wrap items-center gap-2 text-xs text-slate-500">
                  <span className="font-medium text-slate-800">{item.actor?.name ?? "Someone"}</span>
                  {item.actor?.id === ticket.requester.id && <Badge>Requester</Badge>}
                  {item.internal && (
                    <Badge tone="amber">
                      <Lock className="size-3" aria-hidden /> Internal note
                    </Badge>
                  )}
                  <time dateTime={item.created_at} title={formatDateTime(item.created_at)}>
                    {timeAgo(item.created_at)}
                  </time>
                  {item.can_remove && (
                    <span className="-my-1.5 ml-auto">
                      <RemoveButton
                        label={item.internal ? "Remove this note" : "Remove this comment"}
                        path={`/comments/${item.id}`}
                        action={action}
                      >
                        It disappears from the ticket and from everyone's notifications, and the timeline says that you
                        removed it. Emails that have already gone out can't be taken back, so if it had a password or key
                        in it, change that too.
                      </RemoveButton>
                    </span>
                  )}
                </div>
                <p className="text-sm whitespace-pre-wrap text-slate-800">{item.body}</p>
              </div>
            </li>
          ) : (
            <li key={`e-${item.id}`} className="relative flex items-center gap-3 pl-[13px] text-sm text-slate-500">
              <span
                className={clsx(
                  "z-10 size-2.5 shrink-0 rounded-full ring-4 ring-slate-50",
                  item.internal ? "bg-amber-400" : "bg-slate-300",
                )}
                aria-hidden
              />
              <span className="ml-[11px]">
                {describeEvent(item)} ·{" "}
                <time dateTime={item.created_at} title={formatDateTime(item.created_at)}>
                  {timeAgo(item.created_at)}
                </time>
              </span>
            </li>
          ),
        )}
      </ol>
    </section>
  );
}

function Composer({ ticket, action }: { ticket: TicketDetail; action: Action }) {
  const [body, setBody] = useState("");
  const [internal, setInternal] = useState(false);
  const p = ticket.permissions;
  const waitingOnMe = ticket.status === "waiting_on_user" && p.is_requester;

  async function send() {
    if (!body.trim()) return;
    const ok = await action.run("comment", "/comments", jsonBody({ body, internal }));
    if (ok) setBody("");
  }

  return (
    <Card className={clsx("p-4", internal && "ring-amber-300")}>
      {waitingOnMe && (
        <p className="mb-3 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800 ring-1 ring-amber-200 ring-inset">
          The DevOps team is waiting for your answer. Replying sends the ticket back to them.
        </p>
      )}
      <Textarea
        rows={3}
        value={body}
        onChange={(e) => setBody(e.target.value)}
        placeholder={internal ? "Internal note: only the DevOps team sees this" : "Write a comment…"}
        aria-label="Comment"
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) void send();
        }}
      />
      <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
        {p.is_team ? (
          <label className="flex items-center gap-2 text-sm text-slate-700">
            <input
              type="checkbox"
              checked={internal}
              onChange={(e) => setInternal(e.target.checked)}
              className="size-4 rounded border-slate-300 text-amber-600 focus:ring-amber-500"
            />
            <Lock className="size-3.5 text-amber-600" aria-hidden /> Internal note
          </label>
        ) : (
          <span className="text-xs text-slate-500">Ctrl+Enter to send</span>
        )}
        <Button onClick={() => void send()} busy={action.busy === "comment"} disabled={!body.trim()}>
          {internal ? "Add note" : "Comment"}
        </Button>
      </div>
    </Card>
  );
}

// --- sidebar -----------------------------------------------------------------------------

const DONE: Status[] = ["resolved", "closed", "rejected", "duplicate"];

function transitionButton(from: Status, to: Status, team: boolean): { label: string; primary?: boolean } {
  switch (to) {
    case "triaged":
      return { label: DONE.includes(from) ? "Reopen" : "Mark triaged" };
    case "in_progress":
      if (DONE.includes(from)) return team ? { label: "Reopen" } : { label: "It's still broken" };
      return { label: from === "waiting_on_user" ? "Resume work" : "Start work", primary: true };
    case "waiting_on_user":
      return { label: "Ask the requester…" };
    case "resolved":
      return { label: "Resolve…", primary: true };
    case "closed":
      return team ? { label: "Close" } : { label: "Confirm it's fixed", primary: true };
    case "rejected":
      return { label: "Reject…" };
    case "duplicate":
      return { label: "Mark as duplicate…" };
    default:
      return { label: STATUS_META[to].label };
  }
}

function needsDialog(from: Status, to: Status, team: boolean): boolean {
  if (["resolved", "rejected", "duplicate", "waiting_on_user"].includes(to)) return true;
  return !team && to === "in_progress" && DONE.includes(from);
}

function StatusCard({ ticket, action }: { ticket: TicketDetail; action: Action }) {
  const [dialog, setDialog] = useState<Status | null>(null);
  const p = ticket.permissions;
  const buttons = p.transitions.map((to) => ({ to, ...transitionButton(ticket.status, to, p.is_team) }));

  return (
    <Card>
      <CardHeader title="Status" actions={<StatusBadge status={ticket.status} />} />
      <div className="p-4">
        {buttons.length === 0 ? (
          <p className="text-sm text-slate-500">
            {p.is_team
              ? "No further steps."
              : DONE.includes(ticket.status)
                ? "This ticket is done."
                : "The DevOps team will pick this up. You'll see every update here."}
          </p>
        ) : (
          <div className="flex flex-col gap-2">
            {buttons.map((btn) => (
              <Button
                key={btn.to}
                variant={btn.primary ? "primary" : "secondary"}
                busy={action.busy === `move-${btn.to}`}
                onClick={() => {
                  action.clearError();
                  if (needsDialog(ticket.status, btn.to, p.is_team)) setDialog(btn.to);
                  else void action.run(`move-${btn.to}`, "/transition", jsonBody({ to: btn.to }));
                }}
              >
                {btn.label}
              </Button>
            ))}
          </div>
        )}
      </div>
      {dialog && (
        <TransitionDialog ticket={ticket} to={dialog} action={action} onClose={() => setDialog(null)} />
      )}
    </Card>
  );
}

function TransitionDialog({
  ticket,
  to,
  action,
  onClose,
}: {
  ticket: TicketDetail;
  to: Status;
  action: Action;
  onClose: () => void;
}) {
  const categories = useResolutionCategories(to === "resolved");
  const [category, setCategory] = useState("");
  const [rootCause, setRootCause] = useState("");
  const [notes, setNotes] = useState("");
  const [comment, setComment] = useState("");
  const [duplicateOf, setDuplicateOf] = useState("");
  const errors = action.error?.fields ?? {};
  const team = ticket.permissions.is_team;

  const titles: Partial<Record<Status, string>> = {
    resolved: "Resolve ticket",
    rejected: "Reject ticket",
    duplicate: "Mark as duplicate",
    waiting_on_user: "Ask the requester",
    in_progress: "What's still wrong?",
  };

  async function submit() {
    const payload: Record<string, unknown> = { to };
    if (to === "resolved") {
      payload.resolution_category_id = category || null;
      payload.root_cause = rootCause;
      payload.resolution_notes = notes;
    }
    if (to === "duplicate") payload.duplicate_of = duplicateOf;
    if (comment.trim()) payload.comment = comment;
    if (await action.run(`move-${to}`, "/transition", jsonBody(payload))) onClose();
  }

  return (
    <Dialog
      open
      title={titles[to] ?? STATUS_META[to].label}
      onClose={() => {
        action.clearError();
        onClose();
      }}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant={to === "rejected" ? "danger" : "primary"}
            busy={action.busy === `move-${to}`}
            onClick={() => void submit()}
          >
            {transitionButton(ticket.status, to, team).label.replace("…", "")}
          </Button>
        </>
      }
    >
      {action.error && Object.keys(errors).length === 0 && (
        <ErrorBanner>{action.error.message}</ErrorBanner>
      )}
      {to === "resolved" && (
        <>
          <Field label="Resolution category" required error={errors.resolution_category_id}>
            {(a11y) => (
              <Select {...a11y} value={category} onChange={(e) => setCategory(e.target.value)}>
                <option value="">Choose…</option>
                {categories.data?.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field
            label="Root cause"
            required
            error={errors.root_cause}
            help="Internal: only the DevOps team sees this. It feeds the metrics and the assistant."
          >
            {(a11y) => (
              <Textarea {...a11y} rows={3} value={rootCause} onChange={(e) => setRootCause(e.target.value)} />
            )}
          </Field>
          <Field label="Note to the requester" help="Optional. What was done, anything they should know.">
            {(a11y) => <Textarea {...a11y} rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} />}
          </Field>
        </>
      )}
      {to === "duplicate" && (
        <Field label="Duplicate of" required error={errors.duplicate_of} help="The ticket number, e.g. OPS-1042">
          {(a11y) => (
            <Input {...a11y} value={duplicateOf} onChange={(e) => setDuplicateOf(e.target.value)} placeholder="OPS-…" />
          )}
        </Field>
      )}
      {to !== "resolved" && to !== "duplicate" && (
        <Field
          label={
            to === "rejected"
              ? "Why is it rejected?"
              : to === "waiting_on_user"
                ? "What do you need from them?"
                : "Tell the team what's still wrong"
          }
          required={to === "rejected" || (!team && to === "in_progress")}
          error={errors.comment}
          help={team ? "Posted as a comment the requester can see." : undefined}
        >
          {(a11y) => <Textarea {...a11y} rows={4} value={comment} onChange={(e) => setComment(e.target.value)} />}
        </Field>
      )}
    </Dialog>
  );
}

function Person({ name, sub }: { name: string; sub?: ReactNode }) {
  return (
    <div className="flex items-center gap-2.5">
      <Avatar name={name} size="sm" />
      <div className="min-w-0 text-sm">
        <div className="truncate text-slate-900">{name}</div>
        {sub && <div className="truncate text-xs text-slate-500">{sub}</div>}
      </div>
    </div>
  );
}

function PeopleCard({ ticket, action }: { ticket: TicketDetail; action: Action }) {
  const me = useMe();
  const p = ticket.permissions;
  const team = useUserSearch("", "team");
  const [adding, setAdding] = useState(false);

  return (
    <Card>
      <CardHeader title="People" />
      <div className="space-y-5 p-4">
        <div>
          <div className="mb-2 text-xs font-medium tracking-wide text-slate-500 uppercase">Assignee</div>
          {p.can_assign_anyone ? (
            <Select
              aria-label="Assignee"
              value={ticket.assignee?.id ?? ""}
              disabled={action.busy === "assign"}
              onChange={(e) =>
                void action.run("assign", "/assign", jsonBody({ assignee_id: e.target.value || null }))
              }
            >
              <option value="">Unassigned</option>
              {team.data?.map((u) => (
                <option key={u.id} value={u.id}>
                  {u.name}
                </option>
              ))}
            </Select>
          ) : ticket.assignee ? (
            <Person name={ticket.assignee.name} />
          ) : (
            <p className="text-sm text-slate-500">Nobody yet</p>
          )}
          {!p.can_assign_anyone && (p.can_take || p.can_release) && (
            <div className="mt-2">
              {p.can_take ? (
                <Button
                  size="sm"
                  variant="secondary"
                  busy={action.busy === "assign"}
                  onClick={() => void action.run("assign", "/assign", jsonBody({ assignee_id: me.id }))}
                >
                  Take it
                </Button>
              ) : (
                <Button
                  size="sm"
                  variant="ghost"
                  busy={action.busy === "assign"}
                  onClick={() => void action.run("assign", "/assign", jsonBody({ assignee_id: null }))}
                >
                  Release
                </Button>
              )}
            </div>
          )}
        </div>

        <div>
          <div className="mb-2 text-xs font-medium tracking-wide text-slate-500 uppercase">Requester</div>
          <Person name={ticket.requester.name} sub={ticket.team?.name ?? ticket.requester.email} />
        </div>

        <div>
          <div className="mb-2 flex items-center justify-between">
            <span className="text-xs font-medium tracking-wide text-slate-500 uppercase">
              Watchers{ticket.watchers.length > 0 && ` (${ticket.watchers.length})`}
            </span>
            <div className="flex gap-1">
              {p.can_manage_watchers && (
                <button
                  type="button"
                  onClick={() => setAdding((a) => !a)}
                  className="rounded p-1 text-slate-500 hover:bg-slate-100 hover:text-slate-900"
                  aria-label="Add watcher"
                  title="Add watcher"
                >
                  <Plus className="size-4" aria-hidden />
                </button>
              )}
              <button
                type="button"
                onClick={() =>
                  void action.run(
                    "watch",
                    p.is_watching ? `/watchers/${me.id}` : "/watchers",
                    p.is_watching ? { method: "DELETE" } : jsonBody({ user_id: me.id }),
                  )
                }
                className="rounded p-1 text-slate-500 hover:bg-slate-100 hover:text-slate-900"
                aria-label={p.is_watching ? "Stop watching" : "Watch"}
                title={p.is_watching ? "Stop watching" : "Watch"}
              >
                {p.is_watching ? <EyeOff className="size-4" aria-hidden /> : <Eye className="size-4" aria-hidden />}
              </button>
            </div>
          </div>
          {adding && <WatcherPicker ticket={ticket} action={action} onDone={() => setAdding(false)} />}
          {ticket.watchers.length === 0 ? (
            <p className="text-sm text-slate-500">Nobody else is following this.</p>
          ) : (
            <ul className="space-y-2">
              {ticket.watchers.map((w) => (
                <li key={w.id} className="flex items-center justify-between gap-2">
                  <Person name={w.name} />
                  {(p.can_manage_watchers || w.id === me.id) && (
                    <button
                      type="button"
                      onClick={() => void action.run("watch", `/watchers/${w.id}`, { method: "DELETE" })}
                      className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                      aria-label={`Remove ${w.name}`}
                    >
                      <X className="size-3.5" aria-hidden />
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </Card>
  );
}

function WatcherPicker({ ticket, action, onDone }: { ticket: TicketDetail; action: Action; onDone: () => void }) {
  const [q, setQ] = useState("");
  const results = useUserSearch(q);
  const existing = new Set(ticket.watchers.map((w) => w.id));
  const options = (results.data ?? []).filter((u) => !existing.has(u.id)).slice(0, 6);

  return (
    <div className="mb-3 rounded-lg p-2 ring-1 ring-slate-200">
      <Input autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search people…" aria-label="Search people" />
      <ul className="mt-1">
        {options.map((u) => (
          <li key={u.id}>
            <button
              type="button"
              className="w-full rounded-md px-2 py-1.5 text-left hover:bg-slate-50"
              onClick={async () => {
                if (await action.run("watch", "/watchers", jsonBody({ user_id: u.id }))) onDone();
              }}
            >
              <Person name={u.name} sub={u.team ?? u.email} />
            </button>
          </li>
        ))}
        {results.data && options.length === 0 && <li className="px-2 py-1.5 text-sm text-slate-500">No one found</li>}
      </ul>
    </div>
  );
}

const JIRA_TONE = { new: "slate", indeterminate: "sky", done: "emerald" } as const;

function JiraCard({ ticket, action }: { ticket: TicketDetail; action: Action }) {
  const me = useMe();
  const [dialog, setDialog] = useState<"create" | "link" | null>(null);
  const [project, setProject] = useState(ticket.jira_defaults?.project ?? "");
  const [issueType, setIssueType] = useState(ticket.jira_defaults?.issue_type ?? "Task");
  const [linkKey, setLinkKey] = useState("");
  if (!ticket.permissions.is_team || !me.features.jira) return null;
  const jira = ticket.jira;

  async function submit() {
    const ok =
      dialog === "create"
        ? await action.run("jira", "/jira", jsonBody({ project, issue_type: issueType }))
        : await action.run("jira", "/jira/link", jsonBody({ key: linkKey }));
    if (ok) setDialog(null);
  }

  return (
    <Card>
      <CardHeader title="Jira" actions={<Badge tone="slate">Team only</Badge>} />
      <div className="p-4" data-testid="jira-card">
        {jira ? (
          <div className="space-y-3">
            <div className="flex items-center justify-between gap-2">
              <a
                href={jira.url}
                target="_blank"
                rel="noopener noreferrer"
                className="flex items-center gap-1.5 font-mono text-sm font-medium text-brand-700 hover:underline"
              >
                {jira.key} <ExternalLink className="size-3.5" aria-hidden />
              </a>
              {jira.status && <Badge tone={JIRA_TONE[jira.status_category ?? "new"]}>{jira.status}</Badge>}
            </div>
            <div className="text-xs text-slate-500">
              {jira.assignee ? `Assignee: ${jira.assignee}` : "Unassigned in Jira"}
              {jira.synced_at && <> · synced {timeAgo(jira.synced_at)}</>}
            </div>
            <div className="flex gap-2">
              <Button
                size="sm"
                variant="secondary"
                busy={action.busy === "jira-refresh"}
                onClick={() => void action.run("jira-refresh", "/jira/refresh", { method: "POST" })}
              >
                <RefreshCw className="size-3.5" aria-hidden /> Refresh
              </Button>
              <Button
                size="sm"
                variant="ghost"
                busy={action.busy === "jira-unlink"}
                onClick={() => void action.run("jira-unlink", "/jira", { method: "DELETE" })}
              >
                <Unlink className="size-3.5" aria-hidden /> Unlink
              </Button>
            </div>
          </div>
        ) : (
          <div className="space-y-3">
            <p className="text-sm text-slate-500">Track this work in Jira as well.</p>
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="secondary" onClick={() => setDialog("create")}>
                Create issue
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setDialog("link")}>
                Link existing
              </Button>
            </div>
          </div>
        )}
      </div>
      {dialog && (
        <Dialog
          open
          title={dialog === "create" ? "Create a Jira issue" : "Link a Jira issue"}
          onClose={() => {
            action.clearError();
            setDialog(null);
          }}
          footer={
            <>
              <Button variant="secondary" onClick={() => setDialog(null)}>
                Cancel
              </Button>
              <Button busy={action.busy === "jira"} onClick={() => void submit()}>
                {dialog === "create" ? "Create issue" : "Link issue"}
              </Button>
            </>
          }
        >
          {action.error && <ErrorBanner>{action.error.message}</ErrorBanner>}
          {dialog === "create" ? (
            <>
              <p className="text-sm text-slate-600">
                The issue gets the ticket's title, description, form answers and a link back here.
              </p>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="Project key" required>
                  {(a11y) => (
                    <Input
                      {...a11y}
                      className="font-mono uppercase"
                      value={project}
                      onChange={(e) => setProject(e.target.value.toUpperCase())}
                      placeholder="OPS"
                    />
                  )}
                </Field>
                <Field label="Issue type" required>
                  {(a11y) => <Input {...a11y} value={issueType} onChange={(e) => setIssueType(e.target.value)} />}
                </Field>
              </div>
            </>
          ) : (
            <Field label="Issue key or link" required error={action.error?.fields.key} help="e.g. OPS-1234, or paste the browser link">
              {(a11y) => <Input {...a11y} autoFocus value={linkKey} onChange={(e) => setLinkKey(e.target.value)} />}
            </Field>
          )}
        </Dialog>
      )}
    </Card>
  );
}

function PropertiesCard({ ticket, action }: { ticket: TicketDetail; action: Action }) {
  const team = ticket.permissions.is_team;
  const services = useServices();

  const rows: [string, ReactNode][] = [
    [
      "Priority",
      team ? (
        <Select
          aria-label="Priority"
          value={ticket.priority}
          onChange={(e) => void action.run("edit", "", { method: "PATCH", body: JSON.stringify({ priority: e.target.value }) })}
        >
          {(Object.keys(PRIORITY_META) as Priority[]).map((p) => (
            <option key={p} value={p}>
              {p} · {PRIORITY_META[p].label}
            </option>
          ))}
        </Select>
      ) : (
        <PriorityBadge priority={ticket.priority} />
      ),
    ],
    [
      "Service",
      team ? (
        <Select
          aria-label="Service"
          value={ticket.service?.id ?? ""}
          onChange={(e) =>
            void action.run("edit", "", { method: "PATCH", body: JSON.stringify({ service_id: e.target.value || null }) })
          }
        >
          <option value="">None</option>
          {services.data?.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name}
            </option>
          ))}
        </Select>
      ) : (
        <span className="text-sm text-slate-800">{ticket.service?.name ?? "—"}</span>
      ),
    ],
    ["Created", <Time key="c" iso={ticket.created_at} />],
    ["Updated", <Time key="u" iso={ticket.updated_at} />],
  ];
  if (team) rows.push(["First response", ticket.first_response_at ? <Time key="f" iso={ticket.first_response_at} /> : "—"]);
  if (ticket.duplicate_of) {
    rows.push([
      "Duplicate of",
      <Link key="d" to={`/tickets/${ticket.duplicate_of}`} className="text-sm font-medium text-brand-700 hover:underline">
        {ticket.duplicate_of}
      </Link>,
    ]);
  }

  return (
    <Card>
      <CardHeader title="Details" />
      <dl className="space-y-3 p-4">
        {rows.map(([label, value]) => (
          <div key={label} className="grid grid-cols-[6.5rem_1fr] items-center gap-2">
            <dt className="text-xs font-medium tracking-wide text-slate-500 uppercase">{label}</dt>
            <dd className="min-w-0 text-sm text-slate-800">{value}</dd>
          </div>
        ))}
      </dl>
    </Card>
  );
}

function Time({ iso }: { iso: string }) {
  return (
    <time dateTime={iso} title={formatDateTime(iso)}>
      {timeAgo(iso)}
    </time>
  );
}
