import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { MailCheck, MailX, RotateCw } from "lucide-react";

import { useApi } from "../../auth/useMe";
import {
  Badge,
  Button,
  Card,
  DataTable,
  EmptyState,
  ErrorBanner,
  PageHeader,
  TableSkeleton,
} from "../../components/ui";
import { summaryText } from "../../lib/lists";
import { timeAgo } from "../../lib/tickets";
import type { EmailStatus, UnsentEmail } from "../../lib/types";

const KEY = ["admin", "email"];
const REFRESH_MS = 10_000;

/** Email that hasn't gone out yet, so an outage doesn't go unnoticed. */
export function EmailPage() {
  const api = useApi();
  const queryClient = useQueryClient();
  const status = useQuery({
    queryKey: KEY,
    queryFn: () => api<EmailStatus>("/api/admin/email"),
    refetchInterval: (query) => (query.state.data?.unsent ? REFRESH_MS : false),
  });
  const retry = useMutation({
    mutationFn: () => api<EmailStatus>("/api/admin/email/retry", { method: "POST" }),
    onSuccess: (data) => queryClient.setQueryData(KEY, data),
  });
  const { data } = status;
  const error = status.error ?? retry.error;

  return (
    <>
      <PageHeader
        title="Email"
        subtitle="Email that hasn't gone out yet. The portal tries again for three days, then gives up."
        actions={
          <Button disabled={!data?.unsent} busy={retry.isPending} onClick={() => retry.mutate()}>
            <RotateCw className="size-4" aria-hidden /> Try again now
          </Button>
        }
      />
      {error && <ErrorBanner>{error.message}</ErrorBanner>}
      {data?.backend === "log" ? (
        <Card>
          <EmptyState icon={MailX} title="Email is off">
            The portal only writes emails to its log. An operator turns them on by setting PORTAL_EMAIL_BACKEND to smtp
            or ses.
          </EmptyState>
        </Card>
      ) : data ? (
        <p className="text-sm text-slate-600">
          Sent through {data.backend === "ses" ? "Amazon SES" : "an SMTP server"} from {data.sender}.
        </p>
      ) : null}
      {status.isPending ? <TableSkeleton columns={4} /> : data && data.backend !== "log" && <Unsent status={data} />}
    </>
  );
}

function Unsent({ status }: { status: EmailStatus }) {
  if (status.items.length === 0)
    return (
      <Card className="mt-4">
        <EmptyState icon={MailCheck} title="Everything has been sent" />
      </Card>
    );
  return (
    <>
      <p className="mt-4 mb-2 text-sm text-slate-500" data-testid="list-summary">
        {summaryText(status.items.length, status.unsent, "emails")}
      </p>
      <DataTable head={["Email", "Queued", "What went wrong", "Next try"]}>
        {status.items.map((e) => (
          <tr key={e.id}>
            <td className="max-w-md">
              <span className="block font-medium break-words text-slate-900">{e.subject}</span>
              <span className="mt-1 block text-xs break-all text-slate-500">{e.to}</span>
            </td>
            <td className="whitespace-nowrap text-slate-500">{timeAgo(e.created_at)}</td>
            <td className="max-w-sm text-slate-600">
              <span className="line-clamp-3 break-words">{e.last_error ?? "Not tried yet"}</span>
            </td>
            <td>
              <NextTry email={e} />
            </td>
          </tr>
        ))}
      </DataTable>
    </>
  );
}

function NextTry({ email }: { email: UnsentEmail }) {
  if (email.next_attempt_at === null) return <Badge tone="rose">Gave up after {email.attempts} tries</Badge>;
  const soon = new Date(email.next_attempt_at).getTime() - Date.now() < 60_000;
  return (
    <span className="whitespace-nowrap text-slate-600">
      {soon ? "In a moment" : timeAgo(email.next_attempt_at)}
      {email.attempts > 0 && <span className="block text-xs text-slate-500">Failed {email.attempts}×</span>}
    </span>
  );
}
