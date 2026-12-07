import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { useApi } from "../../auth/useMe";
import { Button, Card, ErrorBanner, Input, PageHeader, PriorityBadge, Select, Spinner } from "../../components/ui";
import { formatDuration } from "../../lib/sla";
import { formatDateTime } from "../../lib/tickets";
import type { Priority, SlaPolicy } from "../../lib/types";

type Unit = "m" | "h" | "d";
const UNIT_MINUTES: Record<Unit, number> = { m: 1, h: 60, d: 1440 };

interface Draft {
  priority: Priority;
  response: { value: string; unit: Unit };
  resolution: { value: string; unit: Unit };
}

function split(minutes: number): { value: string; unit: Unit } {
  if (minutes % 1440 === 0) return { value: String(minutes / 1440), unit: "d" };
  if (minutes % 60 === 0) return { value: String(minutes / 60), unit: "h" };
  return { value: String(minutes), unit: "m" };
}

const toMinutes = (d: { value: string; unit: Unit }) => Math.round(Number(d.value) * UNIT_MINUTES[d.unit]);

export function SlaPage() {
  const api = useApi();
  const queryClient = useQueryClient();
  const policies = useQuery({ queryKey: ["sla-policies"], queryFn: () => api<SlaPolicy[]>("/api/sla-policies") });
  const [drafts, setDrafts] = useState<Draft[]>([]);

  useEffect(() => {
    if (policies.data) {
      setDrafts(
        policies.data.map((p) => ({
          priority: p.priority,
          response: split(p.response_minutes),
          resolution: split(p.resolution_minutes),
        })),
      );
    }
  }, [policies.data]);

  const save = useMutation({
    mutationFn: () =>
      api<SlaPolicy[]>("/api/admin/sla-policies", {
        method: "PUT",
        body: JSON.stringify(
          drafts.map((d) => ({
            priority: d.priority,
            response_minutes: toMinutes(d.response),
            resolution_minutes: toMinutes(d.resolution),
          })),
        ),
      }),
    onSuccess: (data) => queryClient.setQueryData(["sla-policies"], data),
  });

  const dirty =
    policies.data !== undefined &&
    drafts.some((d, i) => {
      const p = policies.data[i];
      return p && (toMinutes(d.response) !== p.response_minutes || toMinutes(d.resolution) !== p.resolution_minutes);
    });
  const invalid = drafts.some((d) => !(toMinutes(d.response) > 0) || !(toMinutes(d.resolution) > 0));

  function setPart(i: number, clock: "response" | "resolution", part: Partial<{ value: string; unit: Unit }>) {
    setDrafts((all) => all.map((d, j) => (j === i ? { ...d, [clock]: { ...d[clock], ...part } } : d)));
  }

  return (
    <>
      <PageHeader
        title="SLA targets"
        subtitle="How fast the team answers and resolves, per priority. The clock runs 24/7 and pauses while waiting on the requester."
        actions={
          <Button disabled={!dirty || invalid} busy={save.isPending} onClick={() => save.mutate()}>
            Save targets
          </Button>
        }
      />
      {save.error && (
        <div className="mb-4">
          <ErrorBanner>{save.error.message}</ErrorBanner>
        </div>
      )}
      <Card className="overflow-hidden">
        {policies.isPending ? (
          <div className="p-6">
            <Spinner />
          </div>
        ) : (
          <table className="min-w-full text-sm">
            <thead className="bg-slate-50 text-left text-xs font-medium tracking-wide text-slate-500 uppercase">
              <tr>
                <th className="px-5 py-3">Priority</th>
                <th className="px-3 py-3">First response within</th>
                <th className="px-3 py-3">Resolution within</th>
                <th className="px-5 py-3 text-right">Last changed</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {drafts.map((d, i) => {
                const p = policies.data?.[i];
                return (
                  <tr key={d.priority}>
                    <td className="px-5 py-3">
                      <PriorityBadge priority={d.priority} />
                    </td>
                    {(["response", "resolution"] as const).map((clock) => (
                      <td key={clock} className="px-3 py-3">
                        <div className="flex items-center gap-2">
                          <Input
                            type="number"
                            min={1}
                            className="w-20"
                            aria-label={`${d.priority} ${clock} amount`}
                            value={d[clock].value}
                            onChange={(e) => setPart(i, clock, { value: e.target.value })}
                          />
                          <Select
                            className="w-28"
                            aria-label={`${d.priority} ${clock} unit`}
                            value={d[clock].unit}
                            onChange={(e) => setPart(i, clock, { unit: e.target.value as Unit })}
                          >
                            <option value="m">minutes</option>
                            <option value="h">hours</option>
                            <option value="d">days</option>
                          </Select>
                          <span className="hidden text-xs text-slate-400 lg:inline">
                            = {toMinutes(d[clock]) > 0 ? formatDuration(toMinutes(d[clock]) * 60_000) : "?"}
                          </span>
                        </div>
                      </td>
                    ))}
                    <td className="px-5 py-3 text-right text-xs text-slate-500">
                      {p?.updated_by ? (
                        <>
                          {p.updated_by.name}
                          <br />
                          {formatDateTime(p.updated_at)}
                        </>
                      ) : (
                        "Default"
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
        <p className="border-t border-slate-100 px-5 py-3 text-xs text-slate-500">
          New targets apply to tickets opened from now on, and to tickets whose priority changes.
          The team is warned at 75% of the time; on breach the assignee (or the whole team) and admins are told.
        </p>
      </Card>
    </>
  );
}
