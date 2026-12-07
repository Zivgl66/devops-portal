import clsx from "clsx";
import {
  ChartColumn,
  CircleCheckBig,
  FileCog,
  House,
  Inbox,
  LogOut,
  Brain,
  Menu,
  Plug,
  Server,
  Settings,
  SquarePlus,
  Timer,
  Ticket,
  Users,
  X,
  type LucideIcon,
} from "lucide-react";
import { useState } from "react";
import { NavLink, Outlet } from "react-router";

import { useAuth } from "../auth/AuthContext";
import { useMe } from "../auth/useMe";
import { useNotificationStream } from "../lib/notifications";
import { atLeast } from "../lib/roles";
import type { Role } from "../lib/types";
import { ChatWidget } from "./ChatWidget";
import { NotificationBell } from "./NotificationBell";
import { Avatar, Badge, BrandMark, RoleBadge } from "./ui";

interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
  minRole: Role;
}

const NAV: { section?: string; items: NavItem[] }[] = [
  {
    items: [
      { to: "/", label: "Home", icon: House, minRole: "user" },
      { to: "/tickets", label: "My tickets", icon: Ticket, minRole: "user" },
      { to: "/requests/new", label: "New request", icon: SquarePlus, minRole: "user" },
    ],
  },
  {
    section: "DevOps team",
    items: [
      { to: "/queue", label: "Queue", icon: Inbox, minRole: "contributor" },
      { to: "/dashboard", label: "Dashboard", icon: ChartColumn, minRole: "contributor" },
    ],
  },
  {
    section: "Integrations",
    items: [{ to: "/admin/connectors", label: "Connectors", icon: Plug, minRole: "admin" }],
  },
  {
    section: "Administration",
    items: [
      { to: "/admin/ticket-types", label: "Ticket types", icon: FileCog, minRole: "admin" },
      { to: "/admin/services", label: "Services", icon: Server, minRole: "admin" },
      { to: "/admin/categories", label: "Resolution categories", icon: CircleCheckBig, minRole: "admin" },
      { to: "/admin/sla", label: "SLA targets", icon: Timer, minRole: "admin" },
      { to: "/admin/users", label: "Users & teams", icon: Users, minRole: "admin" },
      { to: "/admin/memory", label: "Memory", icon: Brain, minRole: "admin" },
    ],
  },
];

function Sidebar({ onNavigate, showBell = true }: { onNavigate?: () => void; showBell?: boolean }) {
  const me = useMe();
  const { mode, signOut } = useAuth();

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-2.5 px-5 py-5">
        <BrandMark className="size-8" />
        <div className="min-w-0 flex-1 leading-tight">
          <div className="text-sm font-semibold text-slate-900">DevOps Portal</div>
          <div className="text-xs text-slate-500">Requests &amp; support</div>
        </div>
        {showBell && <NotificationBell />}
      </div>

      <nav className="flex-1 space-y-6 px-3 py-2" aria-label="Main">
        {NAV.map(({ section, items }) => {
          const visible = items.filter((i) => atLeast(me.role, i.minRole));
          if (visible.length === 0) return null;
          return (
            <div key={section ?? "main"}>
              {section && (
                <div className="px-2 pb-1.5 text-xs font-medium tracking-wide text-slate-400 uppercase">
                  {section}
                </div>
              )}
              <ul className="space-y-0.5">
                {visible.map(({ to, label, icon: Icon }) => (
                  <li key={to}>
                    <NavLink
                      to={to}
                      end={to === "/"}
                      onClick={onNavigate}
                      className={({ isActive }) =>
                        clsx(
                          "flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm font-medium transition-colors",
                          isActive
                            ? "bg-brand-50 text-brand-800"
                            : "text-slate-600 hover:bg-slate-100 hover:text-slate-900",
                        )
                      }
                    >
                      <Icon className="size-4 shrink-0" aria-hidden />
                      {label}
                    </NavLink>
                  </li>
                ))}
              </ul>
            </div>
          );
        })}
      </nav>

      <div className="border-t border-slate-200 p-3">
        <div className="flex items-center gap-3 rounded-lg px-2 py-2">
          <Avatar name={me.name} />
          <div className="min-w-0 flex-1">
            <div className="truncate text-sm font-medium text-slate-900" data-testid="current-user">
              {me.name}
            </div>
            <div className="mt-0.5 flex items-center gap-1.5">
              <RoleBadge role={me.role} />
              {mode === "dev" && <Badge tone="amber">Dev</Badge>}
            </div>
          </div>
          <NavLink
            to="/settings"
            onClick={onNavigate}
            className="rounded-md p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-900"
            title="Settings"
            aria-label="Settings"
          >
            <Settings className="size-4" aria-hidden />
          </NavLink>
          <button
            type="button"
            onClick={() => void signOut()}
            className="rounded-md p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-900"
            title="Sign out"
            aria-label="Sign out"
          >
            <LogOut className="size-4" aria-hidden />
          </button>
        </div>
      </div>
    </div>
  );
}

export function AppShell() {
  const [open, setOpen] = useState(false);
  useNotificationStream();

  return (
    <div className="flex min-h-full">
      {/* desktop sidebar */}
      <aside className="hidden w-64 shrink-0 border-r border-slate-200 bg-white md:block">
        <div className="sticky top-0 h-screen">
          <Sidebar />
        </div>
      </aside>

      {/* mobile drawer */}
      {open && (
        <div className="fixed inset-0 z-40 md:hidden">
          <div className="absolute inset-0 bg-slate-900/30" onClick={() => setOpen(false)} />
          <aside className="absolute inset-y-0 left-0 w-72 bg-white shadow-xl">
            <button
              type="button"
              onClick={() => setOpen(false)}
              className="absolute top-4 right-3 rounded-md p-1.5 text-slate-500 hover:bg-slate-100"
              aria-label="Close menu"
            >
              <X className="size-5" aria-hidden />
            </button>
            <Sidebar onNavigate={() => setOpen(false)} showBell={false} />
          </aside>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center gap-3 border-b border-slate-200 bg-white px-4 py-3 md:hidden">
          <button
            type="button"
            onClick={() => setOpen(true)}
            className="rounded-md p-1.5 text-slate-600 hover:bg-slate-100"
            aria-label="Open menu"
          >
            <Menu className="size-5" aria-hidden />
          </button>
          <BrandMark className="size-7" />
          <span className="flex-1 text-sm font-semibold">DevOps Portal</span>
          <NotificationBell align="right" />
        </header>
        <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-8 sm:px-8">
          <Outlet />
        </main>
        <ChatWidget />
      </div>
    </div>
  );
}
