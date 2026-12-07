import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

import { useAuth } from "../auth/AuthContext";
import { useApi } from "../auth/useMe";
import type { NotificationList } from "./types";

export function useNotifications() {
  const api = useApi();
  return useQuery({
    queryKey: ["notifications"],
    queryFn: () => api<NotificationList>("/api/notifications?limit=30"),
    refetchInterval: 120_000, // safety net; the stream below makes it live
  });
}

/**
 * Listens to /api/notifications/stream (server-sent events) and refreshes the bell, the lists
 * and open tickets when something new arrives. Uses fetch because EventSource can't send the
 * bearer token. Reconnects with back-off.
 */
export function useNotificationStream() {
  const { getToken } = useAuth();
  const queryClient = useQueryClient();

  useEffect(() => {
    const controller = new AbortController();
    let retry = 1_000;

    const refresh = () => {
      void queryClient.invalidateQueries({ queryKey: ["notifications"] });
      void queryClient.invalidateQueries({ queryKey: ["tickets"] });
      void queryClient.invalidateQueries({ queryKey: ["ticket"] });
    };

    async function connect() {
      while (!controller.signal.aborted) {
        try {
          const res = await fetch("/api/notifications/stream", {
            headers: { Authorization: `Bearer ${await getToken()}`, Accept: "text/event-stream" },
            signal: controller.signal,
          });
          if (!res.ok || !res.body) throw new Error(`stream HTTP ${res.status}`);
          retry = 1_000;
          const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
          let buffer = "";
          for (;;) {
            const { value, done } = await reader.read();
            if (done) break;
            buffer += value;
            let end: number;
            while ((end = buffer.indexOf("\n\n")) >= 0) {
              const frame = buffer.slice(0, end);
              buffer = buffer.slice(end + 2);
              if (/^event: notification$/m.test(frame)) refresh();
            }
          }
        } catch {
          if (controller.signal.aborted) return;
        }
        await new Promise((r) => setTimeout(r, retry));
        retry = Math.min(retry * 2, 30_000);
      }
    }

    void connect();
    return () => controller.abort();
  }, [getToken, queryClient]);
}
