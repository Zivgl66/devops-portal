import { useQuery } from "@tanstack/react-query";

import { useApi } from "../auth/useMe";
import { Field, Input, Select } from "./ui";

export interface InfraField {
  key: string;
  label: string;
  required: boolean;
  array: boolean;
  help: string;
}

/** Form state: section -> field -> text (arrays as comma-separated text). */
export type InfraDraft = Record<string, Record<string, string>>;
export type Infra = Record<string, Record<string, string | string[]> | null | undefined>;

export const SECTION_LABEL: Record<string, string> = {
  kubernetes: "Kubernetes",
  argocd: "Argo CD",
  jenkins: "Jenkins",
  prometheus: "Prometheus",
  loki: "Loki",
  elasticsearch: "Elasticsearch",
  cloudwatch: "CloudWatch",
  aws: "AWS",
  nexus_iq: "Nexus IQ",
  bitbucket: "Bitbucket",
  azure_devops: "Azure DevOps",
};

export function toDraft(infra: Infra | undefined): InfraDraft {
  const draft: InfraDraft = {};
  for (const [section, values] of Object.entries(infra ?? {})) {
    if (!values) continue;
    draft[section] = Object.fromEntries(
      Object.entries(values).map(([k, v]) => [k, Array.isArray(v) ? v.join(", ") : (v ?? "")]),
    );
  }
  return draft;
}

/** Sections with any value besides the connector name; arrays split on commas. */
export function fromDraft(draft: InfraDraft, fields: Record<string, InfraField[]>): Infra {
  const out: Infra = {};
  for (const [section, values] of Object.entries(draft)) {
    const spec = fields[section] ?? [];
    const filled = spec.some((f) => f.key !== "connector" && (values[f.key] ?? "").trim());
    if (!filled) continue;
    out[section] = Object.fromEntries(
      spec
        .filter((f) => (values[f.key] ?? "").trim() || f.required)
        .map((f) => {
          const text = (values[f.key] ?? "").trim();
          return [f.key, f.array ? text.split(",").map((x) => x.trim()).filter(Boolean) : text];
        }),
    );
  }
  return out;
}

/** One line per mapped system for the services table. */
export function describeInfra(infra: Infra | undefined): string {
  const parts = Object.entries(infra ?? {})
    .filter(([, v]) => v)
    .map(([section, v]) => {
      const first = Object.entries(v!).find(([k, x]) => k !== "connector" && x && x.length)?.[1];
      return `${SECTION_LABEL[section] ?? section}${first ? ` ${Array.isArray(first) ? first.join(",") : first}` : ""}`;
    });
  return parts.join(" · ") || "—";
}

/** "Where it runs": a section per connector type that has a connector (or a saved mapping). */
export function InfraEditor({
  draft,
  onChange,
  errors,
}: {
  draft: InfraDraft;
  onChange: (next: InfraDraft) => void;
  errors?: Record<string, string>;
}) {
  const api = useApi();
  const fields = useQuery({
    queryKey: ["admin", "infra-fields"],
    queryFn: () => api<Record<string, InfraField[]>>("/api/admin/services/infra-fields"),
    staleTime: Infinity,
  });
  const connectors = useQuery({
    queryKey: ["admin", "connectors"],
    queryFn: () => api<{ name: string; type: string }[]>("/api/admin/connectors"),
  });
  const byType = (t: string) => connectors.data?.filter((c) => c.type === t) ?? [];
  const sections = Object.entries(fields.data ?? {}).filter(
    ([section]) => byType(section).length > 0 || draft[section],
  );
  const set = (section: string, key: string, value: string) =>
    onChange({ ...draft, [section]: { ...(draft[section] ?? {}), [key]: value } });

  return (
    <fieldset className="space-y-3 rounded-lg p-3 ring-1 ring-slate-200" data-testid="infra-editor">
      <legend className="px-1 text-sm font-medium text-slate-800">Where it runs</legend>
      <p className="text-xs text-slate-500">
        The diagnosis agent starts here. Fill in the systems this service uses; leave a section
        empty if it doesn't apply. Sections appear once a connector of that kind exists.
      </p>
      {sections.length === 0 && (
        <p className="text-xs text-slate-500">No agent connectors yet (Admin › Connectors).</p>
      )}
      {sections.map(([section, spec]) => (
        <div key={section} className="space-y-2">
          <h4 className="text-xs font-semibold tracking-wide text-slate-500 uppercase">
            {SECTION_LABEL[section] ?? section}
          </h4>
          <div className="grid gap-3 sm:grid-cols-2">
            {spec.map((f) =>
              f.key === "connector" ? (
                <Field key={f.key} label="Connector">
                  {(a11y) => (
                    <Select
                      {...a11y}
                      value={draft[section]?.connector ?? ""}
                      onChange={(e) => set(section, "connector", e.target.value)}
                    >
                      <option value="">Default</option>
                      {byType(section).map((c) => (
                        <option key={c.name} value={c.name}>
                          {c.name}
                        </option>
                      ))}
                    </Select>
                  )}
                </Field>
              ) : (
                <Field
                  key={f.key}
                  label={`${SECTION_LABEL[section] ?? section} ${f.label.toLowerCase()}`}
                  help={f.array ? `${f.help} (comma-separated)`.trim() : f.help}
                  error={errors?.[f.key]}
                >
                  {(a11y) => (
                    <Input {...a11y} value={draft[section]?.[f.key] ?? ""} onChange={(e) => set(section, f.key, e.target.value)} />
                  )}
                </Field>
              ),
            )}
          </div>
        </div>
      ))}
    </fieldset>
  );
}
