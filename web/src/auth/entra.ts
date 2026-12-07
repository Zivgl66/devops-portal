import { InteractionRequiredAuthError, PublicClientApplication } from "@azure/msal-browser";

import type { AuthConfig } from "../lib/types";
import { type AuthBackend, NotSignedInError } from "./backends";

/** Production: Microsoft Entra ID (auth code + PKCE) through MSAL. */
export async function createEntraAuth(config: AuthConfig): Promise<AuthBackend> {
  if (!config.client_id || !config.tenant_id || !config.api_scope) {
    throw new Error("Entra sign-in is enabled but the API sent an incomplete config");
  }
  const origin = window.location.origin;
  const pca = new PublicClientApplication({
    auth: {
      clientId: config.client_id,
      authority: `https://login.microsoftonline.com/${config.tenant_id}`,
      redirectUri: `${origin}/`,
      postLogoutRedirectUri: `${origin}/`,
    },
    cache: { cacheLocation: "sessionStorage" },
  });
  await pca.initialize();

  const result = await pca.handleRedirectPromise();
  if (result?.account) {
    pca.setActiveAccount(result.account);
  } else if (!pca.getActiveAccount()) {
    const [first] = pca.getAllAccounts();
    if (first) pca.setActiveAccount(first);
  }

  const scopes = [config.api_scope];
  return {
    mode: "entra",
    personas: [],
    isSignedIn: () => pca.getActiveAccount() !== null,
    async getToken() {
      const account = pca.getActiveAccount();
      if (!account) throw new NotSignedInError();
      try {
        const token = await pca.acquireTokenSilent({ scopes, account });
        return token.accessToken;
      } catch (err) {
        if (err instanceof InteractionRequiredAuthError) {
          await pca.acquireTokenRedirect({ scopes, account });
        }
        throw err;
      }
    },
    async signIn() {
      await pca.loginRedirect({ scopes });
    },
    async signOut() {
      await pca.logoutRedirect({ account: pca.getActiveAccount() ?? undefined });
    },
  };
}
