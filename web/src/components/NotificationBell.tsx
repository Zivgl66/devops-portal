import { useQueryClient } from "@tanstack/react-query";
import { Bell, CheckCheck } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";

import { useApi } from "../auth/useMe";
import { cn } from "../lib/cn";
import { useNotifications } from "../lib/notifications";
import { timeAgo } from "../lib/tickets";
import type { NotificationItem } from "../lib/types";

/** The bell: unread count, and a panel with the latest notifications. */
export function NotificationBell({ align = "left" }: { align?: "left" | "right" }) {
  const [open, setOpen] = useState(false);
  const notifications = useNotifications();
  const api = useApi();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const panel = useRef<HTMLDivElement>(null);
  const unread = notifications.data?.unread ?? 0;

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (panel.current && !panel.current.contains(e.target as Node)) setOpen(false);
    };
    const escape = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  async function openItem(item: NotificationItem) {
    setOpen(false);
    if (!item.read) {
      await api(`/api/notifications/${item.id}/read`, { method: "POST" });
      void queryClient.invalidateQueries({ queryKey: ["notifications"] });
    }
    if (item.ticket_key) navigate(`/tickets/${item.ticket_key}`);
    else if (item.kind === "email_failing") navigate("/admin/email");
  }

  async function readAll() {
    await api("/api/notifications/read-all", { method: "POST" });
    void queryClient.invalidateQueries({ queryKey: ["notifications"] });
  }

  return (
    <div className="relative" ref={panel}>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="relative rounded-lg p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-900"
        aria-label={unread ? `Notifications, ${unread} unread` : "Notifications"}
        aria-expanded={open}
        data-testid="bell"
      >
        <Bell className="size-5" aria-hidden />
        {unread > 0 && (
          <span
            className="absolute -top-0.5 -right-0.5 flex min-w-[1.15rem] items-center justify-center rounded-full bg-rose-600 px-1 text-[10px] leading-[1.15rem] font-semibold text-white"
            data-testid="bell-count"
          >
            {unread > 99 ? "99+" : unread}
          </span>
        )}
      </button>

      {open && (
        <div
          className={cn(
            "animate-pop-in absolute top-full z-50 mt-2 w-[22rem] max-w-[calc(100vw-2rem)] overflow-hidden rounded-xl bg-white shadow-xl ring-1 ring-slate-200",
            align === "left" ? "left-0" : "right-0",
          )}
          role="dialog"
          aria-label="Notifications"
        >
          <div className="flex items-center justify-between border-b border-slate-100 px-4 py-2.5">
            <span className="text-sm font-semibold text-slate-900">Notifications</span>
            {unread > 0 && (
              <button
                type="button"
                onClick={() => void readAll()}
                className="flex items-center gap-1 text-xs font-medium text-brand-700 hover:underline"
              >
                <CheckCheck className="size-3.5" aria-hidden /> Mark all read
              </button>
            )}
          </div>
          <ul className="max-h-[26rem] divide-y divide-slate-100 overflow-y-auto">
            {notifications.data?.items.length === 0 && (
              <li className="px-4 py-8 text-center text-sm text-slate-500">You're all caught up.</li>
            )}
            {notifications.data?.items.map((item) => (
              <li key={item.id}>
                <button
                  type="button"
                  onClick={() => void openItem(item)}
                  className={cn(
                    "flex w-full gap-3 px-4 py-3 text-left transition-colors hover:bg-slate-50",
                    !item.read && "bg-brand-50/40",
                  )}
                >
                  <span
                    className={cn(
                      "mt-1.5 size-2 shrink-0 rounded-full",
                      item.read ? "bg-transparent" : /^sla_|_failing$/.test(item.kind) ? "bg-rose-500" : "bg-brand-600",
                    )}
                    aria-hidden
                  />
                  <span className="min-w-0 flex-1">
                    <span className={cn("block text-sm", item.read ? "text-slate-600" : "font-medium text-slate-900")}>
                      {item.title}
                    </span>
                    {item.body && <span className="mt-0.5 line-clamp-2 block text-xs text-slate-500">{item.body}</span>}
                    <span className="mt-1 block text-xs text-slate-400">{timeAgo(item.created_at)}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
