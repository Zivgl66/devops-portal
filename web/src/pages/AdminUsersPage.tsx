import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil, Plus, Users } from "lucide-react";
import { useState } from "react";

import { useApi } from "../auth/useMe";
import {
  Badge,
  Button,
  Card,
  CardHeader,
  Dialog,
  EmptyState,
  ErrorBanner,
  Field,
  Input,
  PageHeader,
  RoleBadge,
  Select,
  Spinner,
} from "../components/ui";
import { ApiError, jsonBody } from "../lib/api";
import { timeAgo } from "../lib/tickets";
import type { TeamRow, UserRow } from "../lib/types";

const AUTO = "__auto__";

export function AdminUsersPage() {
  const api = useApi();
  const queryClient = useQueryClient();
  const users = useQuery({ queryKey: ["admin", "users"], queryFn: () => api<UserRow[]>("/api/admin/users") });
  const teams = useQuery({ queryKey: ["admin", "teams"], queryFn: () => api<TeamRow[]>("/api/admin/teams") });
  const [teamDialog, setTeamDialog] = useState<TeamRow | "new" | null>(null);

  const update = useMutation({
    mutationFn: ({ id, body }: { id: string; body: Record<string, unknown> }) =>
      api<UserRow>(`/api/admin/users/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["admin"] });
    },
  });

  return (
    <>
      <PageHeader
        title="Users & teams"
        subtitle="Roles come from Entra app role assignments. Teams decide who sees whose tickets."
      />
      {update.error && <ErrorBanner>{update.error.message}</ErrorBanner>}

      <div className="grid gap-6 xl:grid-cols-3">
        <Card className="overflow-hidden xl:col-span-2">
          <CardHeader title="People who have signed in" />
          {users.isPending && (
            <div className="p-6">
              <Spinner />
            </div>
          )}
          {users.isError && <p className="p-6 text-sm text-rose-700">{users.error.message}</p>}
          {users.data?.length === 0 && <EmptyState icon={Users} title="Nobody has signed in yet" />}
          {users.data && users.data.length > 0 && (
            <div className="overflow-x-auto">
              <table className="min-w-full text-sm">
                <thead className="bg-slate-50 text-left text-xs font-medium tracking-wide text-slate-500 uppercase">
                  <tr>
                    <th className="px-5 py-3">Name</th>
                    <th className="px-3 py-3">Role</th>
                    <th className="px-3 py-3">Team</th>
                    <th className="px-3 py-3">Last seen</th>
                    <th className="px-5 py-3 text-right">Access</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {users.data.map((u) => (
                    <tr key={u.id} className={u.is_active ? undefined : "bg-slate-50 text-slate-400"}>
                      <td className="px-5 py-3">
                        <div className="font-medium text-slate-900">{u.name}</div>
                        <div className="text-xs text-slate-500">{u.email}</div>
                      </td>
                      <td className="px-3 py-3">
                        <RoleBadge role={u.role} />
                      </td>
                      <td className="px-3 py-3">
                        <Select
                          aria-label={`Team for ${u.name}`}
                          className="min-w-[10rem] py-1.5"
                          value={u.team_locked ? (u.team?.id ?? "") : AUTO}
                          onChange={(e) =>
                            update.mutate({
                              id: u.id,
                              body: e.target.value === AUTO ? { team_auto: true } : { team_id: e.target.value || null },
                            })
                          }
                        >
                          <option value={AUTO}>From directory{!u.team_locked && u.team ? `: ${u.team.name}` : ""}</option>
                          <option value="">No team</option>
                          {teams.data?.map((t) => (
                            <option key={t.id} value={t.id}>
                              {t.name}
                            </option>
                          ))}
                        </Select>
                      </td>
                      <td className="px-3 py-3 whitespace-nowrap text-slate-600">{timeAgo(u.last_seen_at)}</td>
                      <td className="px-5 py-3 text-right">
                        {u.is_active ? (
                          <Button size="sm" variant="ghost" onClick={() => update.mutate({ id: u.id, body: { is_active: false } })}>
                            Deactivate
                          </Button>
                        ) : (
                          <Button size="sm" variant="secondary" onClick={() => update.mutate({ id: u.id, body: { is_active: true } })}>
                            Reactivate
                          </Button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <Card className="self-start">
          <CardHeader
            title="Teams"
            actions={
              <Button size="sm" variant="secondary" onClick={() => setTeamDialog("new")}>
                <Plus className="size-3.5" aria-hidden /> New team
              </Button>
            }
          />
          <ul className="divide-y divide-slate-100">
            {teams.data?.map((t) => (
              <li key={t.id} className="flex items-center justify-between px-5 py-2.5 text-sm">
                <span className="text-slate-900">{t.name}</span>
                <span className="flex items-center gap-2">
                  <Badge>
                    {t.members} member{t.members === 1 ? "" : "s"}
                  </Badge>
                  <button
                    type="button"
                    onClick={() => setTeamDialog(t)}
                    className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                    aria-label={`Rename ${t.name}`}
                  >
                    <Pencil className="size-3.5" aria-hidden />
                  </button>
                </span>
              </li>
            ))}
            {teams.data?.length === 0 && <li className="px-5 py-3 text-sm text-slate-500">No teams yet.</li>}
          </ul>
          <p className="border-t border-slate-100 px-5 py-3 text-xs text-slate-500">
            People land in the team named after their Entra department. Pick a team by hand to override it.
          </p>
        </Card>
      </div>

      {teamDialog && <TeamDialog team={teamDialog === "new" ? null : teamDialog} onClose={() => setTeamDialog(null)} />}
    </>
  );
}

function TeamDialog({ team, onClose }: { team: TeamRow | null; onClose: () => void }) {
  const api = useApi();
  const queryClient = useQueryClient();
  const [name, setName] = useState(team?.name ?? "");
  const save = useMutation({
    mutationFn: () =>
      team
        ? api<TeamRow>(`/api/admin/teams/${team.id}`, { method: "PATCH", body: JSON.stringify({ name }) })
        : api<TeamRow>("/api/admin/teams", jsonBody({ name })),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["admin"] });
      onClose();
    },
  });
  const error = save.error instanceof ApiError ? save.error : null;

  return (
    <Dialog
      open
      title={team ? "Rename team" : "New team"}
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
      <Field label="Name" required error={error?.fields.name ?? error?.message}>
        {(a11y) => <Input {...a11y} autoFocus value={name} onChange={(e) => setName(e.target.value)} />}
      </Field>
    </Dialog>
  );
}
