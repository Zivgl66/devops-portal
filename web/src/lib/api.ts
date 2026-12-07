import type { AuthConfig } from "./types";

export class ApiError extends Error {
  readonly status: number;
  /** Per-field messages, when the API explains which inputs were wrong. */
  readonly fields: Record<string, string>;

  constructor(status: number, message: string, fields: Record<string, string> = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.fields = fields;
  }
}

interface ValidationIssue {
  loc?: (string | number)[];
  msg?: string;
}

async function errorFrom(res: Response): Promise<ApiError> {
  let message = res.statusText || `HTTP ${res.status}`;
  let fields: Record<string, string> = {};
  try {
    const body = (await res.json()) as { detail?: unknown };
    const detail = body.detail;
    if (typeof detail === "string") {
      message = detail;
    } else if (Array.isArray(detail)) {
      // FastAPI request validation: [{loc: ["body", "title"], msg: "..."}]
      message = "Some fields need attention";
      for (const issue of detail as ValidationIssue[]) {
        const key = issue.loc?.[issue.loc.length - 1];
        if (key !== undefined && issue.msg) fields[String(key)] = issue.msg;
      }
    } else if (detail && typeof detail === "object") {
      const d = detail as { message?: string; fields?: Record<string, string> };
      message = d.message ?? message;
      fields = d.fields ?? {};
    }
  } catch {
    // not JSON; keep the status text
  }
  const sentence = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);
  for (const key of Object.keys(fields)) fields[key] = sentence(fields[key]);
  return new ApiError(res.status, sentence(message), fields);
}

export async function loadAuthConfig(): Promise<AuthConfig> {
  const res = await fetch("/api/auth/config", { headers: { Accept: "application/json" } });
  if (!res.ok) throw await errorFrom(res);
  return (await res.json()) as AuthConfig;
}

export type TokenGetter = () => Promise<string>;

async function authorized(getToken: TokenGetter, path: string, init: RequestInit) {
  const token = await getToken();
  const headers = new Headers(init.headers);
  headers.set("Authorization", `Bearer ${token}`);
  if (typeof init.body === "string" && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const res = await fetch(path, { ...init, headers });
  if (!res.ok) throw await errorFrom(res);
  return res;
}

/** Authenticated JSON request against the portal API. */
export async function apiRequest<T>(
  getToken: TokenGetter,
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  const res = await authorized(getToken, path, { ...init, headers });
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/** Authenticated download (attachments need the bearer token, so no plain <a href>). */
export async function apiBlob(getToken: TokenGetter, path: string): Promise<Blob> {
  const res = await authorized(getToken, path, {});
  return res.blob();
}

export function jsonBody(value: unknown): RequestInit {
  return { method: "POST", body: JSON.stringify(value) };
}
