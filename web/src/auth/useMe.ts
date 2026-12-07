import { useQuery } from "@tanstack/react-query";
import { createContext, useContext } from "react";

import { ApiError, apiRequest } from "../lib/api";
import type { Me } from "../lib/types";
import { useAuth } from "./AuthContext";

/** Fetches the signed-in user. Used once, at the top of the signed-in app. */
export function useMeQuery() {
  const { getToken } = useAuth();
  return useQuery({
    queryKey: ["me"],
    queryFn: () => apiRequest<Me>(getToken, "/api/me"),
    retry: (count, err) => !(err instanceof ApiError && err.status < 500) && count < 2,
    staleTime: 60_000,
  });
}

export const MeContext = createContext<Me | null>(null);

/** The signed-in user, for any component rendered inside the signed-in app. */
export function useMe(): Me {
  const me = useContext(MeContext);
  if (!me) throw new Error("useMe must be used inside the signed-in app");
  return me;
}

/** An authenticated request function bound to the current session. */
export function useApi() {
  const { getToken } = useAuth();
  return <T,>(path: string, init?: RequestInit) => apiRequest<T>(getToken, path, init);
}
