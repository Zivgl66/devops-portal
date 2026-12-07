import type { APIRequestContext } from "@playwright/test";

export const MAILPIT_URL = process.env.MAILPIT_URL ?? "http://localhost:8025";
export const FAKE_JIRA_URL = process.env.FAKE_JIRA_URL ?? "http://localhost:8031";

/** Calls the portal API as a dev persona (to set up data without clicking through the UI). */
export async function apiAs(request: APIRequestContext, persona: string) {
  const login = await request.post("/api/auth/dev/login", { data: { persona } });
  const { access_token } = (await login.json()) as { access_token: string };
  const headers = { Authorization: `Bearer ${access_token}` };
  await request.get("/api/me", { headers }); // make sure the user row exists
  return {
    get: async (path: string) => (await request.get(path, { headers })).json(),
    post: async (path: string, data?: unknown) => (await request.post(path, { headers, data })).json(),
    put: async (path: string, data: unknown) => (await request.put(path, { headers, data })).json(),
  };
}

export async function mailTo(request: APIRequestContext, address: string, subjectHas: string) {
  const res = await request.get(`${MAILPIT_URL}/api/v1/search`, {
    params: { query: `to:${address} subject:"${subjectHas}"` },
  });
  const body = (await res.json()) as { messages_count: number };
  return body.messages_count;
}
