import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Merge, Pencil, Plus, Users } from "lucide-react";
import { useEffect, useState } from "react";

import { useApi } from "../auth/useMe";
import {
  Badge,
  Button,
  Card,
  CardHeader,
  DataTable,
  Dialog,
  EmptyState,
  ErrorBanner,
  Field,
  Input,
  ListFooter,
  ListSummary,
  PageHeader,
  RoleBadge,
  SearchInput,
  Select,
  Spinner,
} from "../components/ui";
import { ApiError, jsonBody } from "../lib/api";
import { PAGE_SIZES } from "../lib/lists";
import { timeAgo } from "../lib/tickets";
import type { TeamRow, UserRow } from "../lib/types";

const AUTO = "__auto__";

/** Which departments feed a team, when its name alone doesn't say so. */
function departmentNote({ name, departments }: TeamRow): string | null {
  if (departments.length === 0 || (departments.length === 1 && departments[0] === name)) return null;
  return `${departments.length === 1 ? "Department" : "Departments"}: ${departments.join(", ")}`;
}

interface UserPage {
  items: UserRow[];
  total: number;
  page: number;
  page_size: number;
}

export function AdminUsersPage() {
  const api = useApi();
  const queryClient = useQueryClient();
  const [q, setQ] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<number>(PAGE_SIZES[0]);
  useEffect(() => {
    const handle = setTimeout(() => {
      setSearch(q.trim());
      setPage(1);
    }, 300);
    return () => clearTimeout(handle);
  }, [q]);
  const params = new URLSearchParams({ page: String(page), page_size: String(pageSize) });
  if (search) params.set("q", search);
  const users = useQuery({
    queryKey: ["admin", "users", params.toString()],
    queryFn: () => api<UserPage>(`/api/admin/users?${params}`),
    placeholderData: keepPreviousData,
  });
  const teams = useQuery({ queryKey: ["admin", "teams"], queryFn: () => api<TeamRow[]>("/api/admin/teams") });
  const [teamDialog, setTeamDialog] = useState<TeamRow | "new" | null>(null);
  const [merging, setMerging] = useState<TeamRow | null>(null);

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

      <div className="grid gap-6 min-[1400px]:grid-cols-[minmax(0,1fr)_18rem]">
        <div className="min-w-0">
          <SearchInput value={q} onChange={setQ} placeholder="Search name / email / team…" label="Search people" />
          <ListSummary
            shown={users.data?.items.length ?? 0}
            total={users.data?.total ?? 0}
            noun="people"
            pageSize={pageSize}
            onPageSize={(n) => {
              setPageSize(n);
              setPage(1);
            }}
          />
          {users.isPending && (
            <Card className="p-6">
              <Spinner />
            </Card>
          )}
          {users.isError && <ErrorBanner>{users.error.message}</ErrorBanner>}
          {users.data?.items.length === 0 && (
            <Card>
              <EmptyState icon={Users} title={search ? "Nobody matches" : "Nobody has signed in yet"} />
            </Card>
          )}
          {users.data && users.data.items.length > 0 && (
            <DataTable head={["Name", "Role", "Team", "Last seen", "Access"]}>
              {users.data.items.map((u) => (
                <tr key={u.id} className={u.is_active ? undefined : "text-slate-400"}>
                  <td>
                    <div className="font-medium text-slate-900">{u.name}</div>
                    <div className="text-xs text-slate-500">{u.email}</div>
                  </td>
                  <td>
                    <RoleBadge role={u.role} />
                  </td>
                  <td>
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
                  <td className="whitespace-nowrap text-slate-500">{timeAgo(u.last_seen_at)}</td>
                  <td className="text-right">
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
            </DataTable>
          )}
          {users.data && <ListFooter page={page} pageSize={pageSize} total={users.data.total} onPage={setPage} />}
        </div>

        <Card className="self-start">
          <CardHeader
            title="Teams"
            actions={
              <Button size="sm" variant="secondary" onClick={() => setTeamDialog("new")}>
                <Plus className="size-3.5" aria-hidden /> New team
              </Button>
            }
          />
          <ul className="divide-y divide-slate-100" aria-label="Teams">
            {teams.data?.map((t) => (
              <li key={t.id} className="flex items-center justify-between gap-2 px-5 py-2.5 text-sm">
                <span className="min-w-0 break-words">
                  <span className="text-slate-900">{t.name}</span>
                  {departmentNote(t) && <span className="block text-xs text-slate-500">{departmentNote(t)}</span>}
                </span>
                <span className="flex shrink-0 items-center gap-1">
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
                  {teams.data.length > 1 && (
                    <button
                      type="button"
                      onClick={() => setMerging(t)}
                      className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                      aria-label={`Merge ${t.name} into another team`}
                    >
                      <Merge className="size-3.5" aria-hidden />
                    </button>
                  )}
                </span>
              </li>
            ))}
            {teams.data?.length === 0 && <li className="px-5 py-3 text-sm text-slate-500">No teams yet.</li>}
          </ul>
          <p className="border-t border-slate-100 px-5 py-3 text-xs text-slate-500">
            People land in the team named after their Entra department. Renamed and merged teams keep their departments.
            Pick a team by hand to override it.
          </p>
        </Card>
      </div>

      {teamDialog && <TeamDialog team={teamDialog === "new" ? null : teamDialog} onClose={() => setTeamDialog(null)} />}
      {merging && <MergeDialog team={merging} teams={teams.data ?? []} onClose={() => setMerging(null)} />}
    </>
  );
}

function MergeDialog({ team, teams, onClose }: { team: TeamRow; teams: TeamRow[]; onClose: () => void }) {
  const api = useApi();
  const queryClient = useQueryClient();
  const [into, setInto] = useState("");
  const merge = useMutation({
    mutationFn: () => api<TeamRow>(`/api/admin/teams/${team.id}/merge`, jsonBody({ into })),
    onSuccess: () => {
      void queryClient.invalidateQueries(); // tickets, services and the dashboard show teams too
      onClose();
    },
  });

  return (
    <Dialog
      open
      title={`Merge ${team.name}`}
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="danger" busy={merge.isPending} disabled={!into} onClick={() => merge.mutate()}>
            Merge teams
          </Button>
        </>
      }
    >
      <p className="text-sm text-slate-600">
        Everyone in {team.name} moves to the team you pick, along with its tickets and services. People in both teams
        will then see each other's tickets. {team.name} is deleted, and this can't be undone.
      </p>
      <Field label="Merge into" required error={merge.error?.message}>
        {(a11y) => (
          <Select {...a11y} value={into} onChange={(e) => setInto(e.target.value)}>
            <option value="">Pick a team</option>
            {teams
              .filter((t) => t.id !== team.id)
              .map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
          </Select>
        )}
      </Field>
    </Dialog>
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
