import {
  Brain,
  ChartColumn,
  ChevronDown,
  ChevronLeft,
  CircleCheckBig,
  FileCog,
  House,
  Inbox,
  LogOut,
  Menu,
  Moon,
  Plug,
  Server,
  Settings,
  Shield,
  SquarePlus,
  Stethoscope,
  Sun,
  Ticket,
  Timer,
  Users,
  X,
  type LucideIcon,
} from "lucide-react";
import { useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router";

import { useAuth } from "../auth/AuthContext";
import { useMe } from "../auth/useMe";
import { cn } from "../lib/cn";
import { useNotificationStream } from "../lib/notifications";
import { useTicketCounts } from "../lib/queries";
import { atLeast } from "../lib/roles";
import { useTheme } from "../lib/theme";
import type { Role } from "../lib/types";
import { ChatWidget } from "./ChatWidget";
import { NotificationBell } from "./NotificationBell";
import { Avatar, Badge, BrandMark, RoleBadge } from "./ui";

interface NavLeaf {
  to: string;
  label: string;
  icon: LucideIcon;
  minRole: Role;
  badge?: "unassigned";
  soon?: boolean; // planned, not built yet: shown dimmed with a SOON tag
}

interface NavGroup {
  group: string;
  label: string;
  icon: LucideIcon;
  items: NavLeaf[];
}

type NavEntry = NavLeaf | NavGroup;

const NAV: NavEntry[] = [
  { to: "/", label: "Home", icon: House, minRole: "user" },
  {
    group: "requests",
    label: "Requests",
    icon: Ticket,
    items: [
      { to: "/requests/new", label: "New request", icon: SquarePlus, minRole: "user" },
      { to: "/tickets", label: "My tickets", icon: Ticket, minRole: "user" },
      { to: "/queue", label: "Queue", icon: Inbox, minRole: "contributor", badge: "unassigned" },
    ],
  },
  { to: "/dashboard", label: "Dashboard", icon: ChartColumn, minRole: "contributor" },
  { to: "/diagnosis", label: "Diagnosis agent", icon: Stethoscope, minRole: "contributor", soon: true },
  {
    group: "admin",
    label: "Admin",
    icon: Shield,
    items: [
      { to: "/admin/ticket-types", label: "Ticket types", icon: FileCog, minRole: "admin" },
      { to: "/admin/services", label: "Services", icon: Server, minRole: "admin" },
      { to: "/admin/categories", label: "Resolution categories", icon: CircleCheckBig, minRole: "admin" },
      { to: "/admin/sla", label: "SLA targets", icon: Timer, minRole: "admin" },
      { to: "/admin/users", label: "Users & teams", icon: Users, minRole: "admin" },
    ],
  },
  {
    group: "integrations",
    label: "Integrations",
    icon: Plug,
    items: [
      { to: "/admin/connectors", label: "Connectors", icon: Plug, minRole: "admin" },
      { to: "/admin/memory", label: "Memory", icon: Brain, minRole: "admin" },
    ],
  },
];

const ROW = "flex min-h-11 items-center gap-3 rounded-lg px-3 py-2 text-sm transition-colors";

function readCollapsed(): Record<string, boolean> {
  try {
    return JSON.parse(localStorage.getItem("portal-nav-collapsed") ?? "{}") as Record<string, boolean>;
  } catch {
    return {};
  }
}

function NavRow({ item, count, onNavigate, indent }: { item: NavLeaf; count?: number; onNavigate?: () => void; indent?: boolean }) {
  const Icon = item.icon;
  if (item.soon) {
    return (
      <div className={cn(ROW, "cursor-default text-slate-400", indent && "pl-9")} aria-disabled="true">
        <Icon className="size-4 shrink-0" aria-hidden />
        <span className="flex-1">{item.label}</span>
        <span className="text-[10px] font-semibold tracking-wider text-slate-400 uppercase">Soon</span>
      </div>
    );
  }
  return (
    <NavLink
      to={item.to}
      end={item.to === "/"}
      onClick={onNavigate}
      className={({ isActive }) =>
        cn(
          ROW,
          indent && "pl-9",
          isActive
            ? "bg-slate-100 font-medium text-slate-900"
            : "text-slate-500 hover:bg-slate-100 hover:text-slate-900",
        )
      }
    >
      <Icon className="size-4 shrink-0" aria-hidden />
      <span className="flex-1">{item.label}</span>
      {count !== undefined && count > 0 && (
        <span
          className="min-w-5 rounded-full bg-violet-100 px-1.5 text-center text-xs font-semibold text-violet-800 tabular-nums"
          aria-label={`${count} waiting`}
        >
          {count}
        </span>
      )}
    </NavLink>
  );
}

function Sidebar({ onNavigate, showBell = true }: { onNavigate?: () => void; showBell?: boolean }) {
  const me = useMe();
  const { mode, signOut } = useAuth();
  const { theme, setPref } = useTheme();
  const location = useLocation();
  const counts = useTicketCounts().data;
  const [collapsed, setCollapsed] = useState(readCollapsed);
  const canSee = (i: NavLeaf) => atLeast(me.role, i.minRole);
  const countFor = (i: NavLeaf) => (i.badge === "unassigned" ? counts?.unassigned_open : undefined);

  function toggle(group: string) {
    const next = { ...collapsed, [group]: !collapsed[group] };
    setCollapsed(next);
    try {
      localStorage.setItem("portal-nav-collapsed", JSON.stringify(next));
    } catch {
      // storage blocked: the state lasts for this page
    }
  }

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

      <nav className="flex-1 space-y-1 overflow-y-auto px-3 py-2" aria-label="Main">
        {location.pathname.startsWith("/admin") && (
          <NavLink to="/" onClick={onNavigate} className="mb-2 flex items-center gap-1 px-3 py-1 text-xs text-slate-500 hover:text-slate-900">
            <ChevronLeft className="size-3.5" aria-hidden /> Back to home
          </NavLink>
        )}
        {NAV.map((entry) => {
          if (!("group" in entry)) {
            if (!canSee(entry)) return null;
            return <NavRow key={entry.to} item={entry} count={countFor(entry)} onNavigate={onNavigate} />;
          }
          const visible = entry.items.filter(canSee);
          if (visible.length === 0) return null;
          const hasActive = visible.some((i) => location.pathname.startsWith(i.to));
          const open = hasActive || !collapsed[entry.group];
          const GroupIcon = entry.icon;
          return (
            <div key={entry.group}>
              <button
                type="button"
                onClick={() => toggle(entry.group)}
                aria-expanded={open}
                className={cn(ROW, "w-full text-slate-500 hover:bg-slate-100 hover:text-slate-900")}
              >
                <GroupIcon className="size-4 shrink-0" aria-hidden />
                <span className="flex-1 text-left">{entry.label}</span>
                <ChevronDown className={cn("size-4 transition-transform duration-200", !open && "-rotate-90")} aria-hidden />
              </button>
              {/* always rendered so it can animate; inert (not focusable) while collapsed */}
              <div className="nav-collapse" data-open={open} inert={!open}>
                <div className="space-y-0.5">
                  {visible.map((item) => (
                    <NavRow key={item.to} item={item} count={countFor(item)} onNavigate={onNavigate} indent />
                  ))}
                </div>
              </div>
            </div>
          );
        })}
      </nav>

      <div className="border-t border-slate-200 p-3">
        <div className="flex items-center gap-2 rounded-lg px-2 py-2">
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
          <button
            type="button"
            onClick={() => setPref(theme === "dark" ? "light" : "dark")}
            className="rounded-md p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-900"
            title={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
            aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
          >
            {theme === "dark" ? <Sun className="size-4" aria-hidden /> : <Moon className="size-4" aria-hidden />}
          </button>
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
  const location = useLocation();
  useNotificationStream();

  return (
    <div className="flex min-h-full">
      {/* desktop sidebar */}
      <aside className="hidden w-64 shrink-0 border-r border-slate-200 md:block">
        <div className="sticky top-0 z-20 h-screen">
          <Sidebar />
        </div>
      </aside>

      {/* mobile drawer */}
      {open && (
        <div className="fixed inset-0 z-40 md:hidden">
          <div className="animate-fade-in absolute inset-0 bg-black/60" onClick={() => setOpen(false)} />
          <aside className="animate-slide-in-left absolute inset-y-0 left-0 w-72 bg-white shadow-xl">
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
        <header className="flex items-center gap-3 border-b border-slate-200 px-4 py-3 md:hidden">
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
        <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-8 sm:px-10">
          {/* keyed on the path: each section fades in; the sidebar and chat stay put */}
          <div key={location.pathname} className="animate-page-in">
            <Outlet />
          </div>
        </main>
        <ChatWidget />
      </div>
    </div>
  );
}
