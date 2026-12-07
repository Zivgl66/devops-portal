import { useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";

import type { AuthBackend } from "./backends";

interface AuthState {
  mode: AuthBackend["mode"];
  personas: AuthBackend["personas"];
  signedIn: boolean;
  getToken: () => Promise<string>;
  signIn: (persona?: string) => Promise<void>;
  signOut: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ backend, children }: { backend: AuthBackend; children: ReactNode }) {
  const queryClient = useQueryClient();
  const [signedIn, setSignedIn] = useState(() => backend.isSignedIn());

  const signIn = useCallback(
    async (persona?: string) => {
      await backend.signIn(persona);
      setSignedIn(backend.isSignedIn());
    },
    [backend],
  );

  const signOut = useCallback(async () => {
    await backend.signOut();
    queryClient.clear();
    setSignedIn(backend.isSignedIn());
  }, [backend, queryClient]);

  const value = useMemo<AuthState>(
    () => ({
      mode: backend.mode,
      personas: backend.personas,
      signedIn,
      getToken: () => backend.getToken(),
      signIn,
      signOut,
    }),
    [backend, signedIn, signIn, signOut],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}
