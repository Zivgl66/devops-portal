import type { AuthConfig, DevPersona } from "../lib/types";

export class NotSignedInError extends Error {
  constructor() {
    super("not signed in");
    this.name = "NotSignedInError";
  }
}

/** How the SPA signs people in. One implementation per PORTAL_AUTH_MODE. */
export interface AuthBackend {
  mode: "dev" | "entra";
  personas: DevPersona[];
  isSignedIn(): boolean;
  getToken(): Promise<string>;
  signIn(persona?: string): Promise<void>;
  signOut(): Promise<void>;
}

const DEV_TOKEN_KEY = "devops-portal.devToken";

/** Development: pick a persona, the API signs a short-lived token for it. */
export function createDevAuth(config: AuthConfig): AuthBackend {
  return {
    mode: "dev",
    personas: config.dev_personas,
    isSignedIn: () => localStorage.getItem(DEV_TOKEN_KEY) !== null,
    async getToken() {
      const token = localStorage.getItem(DEV_TOKEN_KEY);
      if (!token) throw new NotSignedInError();
      return token;
    },
    async signIn(persona) {
      const res = await fetch("/api/auth/dev/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ persona }),
      });
      if (!res.ok) throw new Error(`dev sign-in failed (HTTP ${res.status})`);
      const body = (await res.json()) as { access_token: string };
      localStorage.setItem(DEV_TOKEN_KEY, body.access_token);
    },
    async signOut() {
      localStorage.removeItem(DEV_TOKEN_KEY);
    },
  };
}

/** Picks the backend for the API's auth mode. MSAL is loaded only when Entra is on. */
export async function createAuthBackend(config: AuthConfig): Promise<AuthBackend> {
  if (config.mode === "dev") return createDevAuth(config);
  const { createEntraAuth } = await import("./entra");
  return createEntraAuth(config);
}
