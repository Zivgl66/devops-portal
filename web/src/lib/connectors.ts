// Admin > Connectors (api/app/routes/connectors.py).

export interface ConnectorRow {
  name: string;
  type: string;
  source: "git" | "ui" | "env";
  enabled: boolean;
  in_use: boolean;
  config: Record<string, unknown>;
  secrets: Record<string, boolean>;
  error: string | null;
  last_test: { ok: boolean; message: string; tested_at: string } | null;
}

export interface JsonSchemaProperty {
  type?: string;
  items?: { type?: string; $ref?: string };
  anyOf?: unknown[];
  enum?: unknown[];
  default?: unknown;
  description?: string;
  title?: string;
}

export interface ConnectorType {
  type: string;
  label: string;
  description: string;
  schema: { properties?: Record<string, JsonSchemaProperty>; required?: string[] };
  secret_fields: string[];
  writes: boolean;
}

export type FormField =
  | { key: string; label: string; help?: string; kind: "enum"; options: string[]; default: unknown }
  | {
      key: string;
      label: string;
      help?: string;
      // list = strings, typed comma-separated; json = anything structured (edited as JSON)
      kind: "string" | "number" | "boolean" | "list" | "json";
      default: unknown;
    };

/** The form a connector type's JSON schema (from pydantic) describes, in declaration order. */
export function formFields(schema: ConnectorType["schema"]): FormField[] {
  return Object.entries(schema.properties ?? {}).map(([key, p]) => {
    const base = { key, label: key, help: p.description, default: p.default ?? "" };
    if (Array.isArray(p.enum)) return { ...base, kind: "enum", options: p.enum.map(String) };
    if (p.type === "boolean") return { ...base, kind: "boolean", default: p.default ?? false };
    if (p.type === "integer" || p.type === "number") return { ...base, kind: "number" };
    if (p.type === "array" && p.items?.type === "string") return { ...base, kind: "list", default: p.default ?? [] };
    if (p.type === "array" || p.type === "object" || p.anyOf || p.items?.$ref) {
      return { ...base, kind: "json", default: p.default ?? (p.type === "array" ? [] : {}) };
    }
    return { ...base, kind: "string" };
  });
}

// --- the catalog (api/app/connectors/catalog.py) --------------------------------------------

export interface CatalogItem {
  type: string;
  label: string;
  status: "built" | "settings" | "planned";
  phase: number;
  description: string;
  read_tools: string[];
  write_tools: string[];
  config: string[];
  secrets: string[];
  notes: string[];
  configurable: boolean;
}

export interface CatalogCategory {
  key: string;
  label: string;
  items: CatalogItem[];
}

export interface GroupedItem extends CatalogItem {
  connectors: ConnectorRow[];
}

/** The catalog with each type's configured connectors attached. Connectors whose type the
 * catalog doesn't know (shouldn't happen) land in an "Other" group so nothing is hidden. */
export function groupConnectors(
  catalog: CatalogCategory[],
  rows: ConnectorRow[],
): { key: string; label: string; items: GroupedItem[] }[] {
  const known = new Set(catalog.flatMap((c) => c.items.map((i) => i.type)));
  const groups = catalog.map((c) => ({
    key: c.key,
    label: c.label,
    items: c.items.map((i) => ({ ...i, connectors: rows.filter((r) => r.type === i.type) })),
  }));
  const strays = rows.filter((r) => !known.has(r.type));
  if (strays.length) {
    const types = [...new Set(strays.map((r) => r.type))];
    groups.push({
      key: "other",
      label: "Other",
      items: types.map((t) => ({
        type: t, label: t, status: "built" as const, phase: 0, description: "", read_tools: [],
        write_tools: [], config: [], secrets: [], notes: [], configurable: false,
        connectors: strays.filter((r) => r.type === t),
      })),
    });
  }
  return groups;
}

export function statusLabel(item: Pick<CatalogItem, "status" | "phase">): string {
  if (item.status === "planned") return `Planned (Phase ${item.phase})`;
  if (item.status === "settings") return "Uses settings for now";
  return "Available";
}
