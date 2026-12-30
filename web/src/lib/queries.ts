import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";

import { useApi } from "../auth/useMe";
import type { DashboardOptions } from "./dashboard";
import type {
  Ref,
  Service,
  TicketCounts,
  TicketDetail,
  TicketPage,
  TicketType,
  UserSearchResult,
} from "./types";

export function useTicketTypes() {
  const api = useApi();
  return useQuery({
    queryKey: ["ticket-types"],
    queryFn: () => api<TicketType[]>("/api/ticket-types"),
    staleTime: 5 * 60_000,
  });
}

export function useServices() {
  const api = useApi();
  return useQuery({
    queryKey: ["services"],
    queryFn: () => api<Service[]>("/api/services"),
    staleTime: 5 * 60_000,
  });
}

export function useResolutionCategories(enabled = true) {
  const api = useApi();
  return useQuery({
    queryKey: ["resolution-categories"],
    queryFn: () => api<Ref[]>("/api/resolution-categories"),
    staleTime: 5 * 60_000,
    enabled,
  });
}

/** What the DevOps team can filter tickets by, in the queue and on the dashboard. */
export function useFilterOptions(enabled = true) {
  const api = useApi();
  return useQuery({
    queryKey: ["dashboard", "options"],
    queryFn: () => api<DashboardOptions>("/api/dashboard/options"),
    staleTime: 5 * 60_000,
    enabled,
  });
}

export function useTicket(key: string) {
  const api = useApi();
  return useQuery({
    queryKey: ["ticket", key],
    queryFn: () => api<TicketDetail>(`/api/tickets/${encodeURIComponent(key)}`),
  });
}

export function useTicketList(params: URLSearchParams) {
  const api = useApi();
  const qs = params.toString();
  return useQuery({
    queryKey: ["tickets", qs],
    queryFn: () => api<TicketPage>(`/api/tickets${qs ? `?${qs}` : ""}`),
    placeholderData: keepPreviousData,
  });
}

export function useTicketCounts() {
  const api = useApi();
  return useQuery({
    queryKey: ["tickets", "counts"],
    queryFn: () => api<TicketCounts>("/api/tickets/counts"),
    staleTime: 30_000,
  });
}

export function useUserSearch(q: string, role?: "team") {
  const api = useApi();
  const params = new URLSearchParams({ q });
  if (role) params.set("role", role);
  return useQuery({
    queryKey: ["users", params.toString()],
    queryFn: () => api<UserSearchResult[]>(`/api/users?${params}`),
    staleTime: 60_000,
  });
}

/** After a ticket changes: store the fresh copy and refresh every list and count. */
export function useTicketUpdated() {
  const queryClient = useQueryClient();
  return (ticket: TicketDetail) => {
    queryClient.setQueryData(["ticket", ticket.key], ticket);
    void queryClient.invalidateQueries({ queryKey: ["tickets"] });
  };
}
