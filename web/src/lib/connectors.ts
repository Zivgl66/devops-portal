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
  | { key: string; label: string; help?: string; kind: "string" | "number" | "boolean"; default: unknown };

/** The form a connector type's JSON schema (from pydantic) describes, in declaration order. */
export function formFields(schema: ConnectorType["schema"]): FormField[] {
  return Object.entries(schema.properties ?? {}).map(([key, p]) => {
    const base = { key, label: key, help: p.description, default: p.default ?? "" };
    if (Array.isArray(p.enum)) return { ...base, kind: "enum", options: p.enum.map(String) };
    if (p.type === "boolean") return { ...base, kind: "boolean", default: p.default ?? false };
    if (p.type === "integer" || p.type === "number") return { ...base, kind: "number" };
    return { ...base, kind: "string" };
  });
}
