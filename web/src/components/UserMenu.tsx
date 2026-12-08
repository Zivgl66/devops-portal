import { ChevronsUpDown, LogOut, Monitor, Moon, Settings, Sun, type LucideIcon } from "lucide-react";
import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { useNavigate } from "react-router";

import { useAuth } from "../auth/AuthContext";
import { useMe } from "../auth/useMe";
import { cn } from "../lib/cn";
import { useTheme, type ThemePref } from "../lib/theme";
import { Avatar, Badge, RoleBadge } from "./ui";

const THEMES: { value: ThemePref; label: string; icon: LucideIcon }[] = [
  { value: "dark", label: "Dark", icon: Moon },
  { value: "light", label: "Light", icon: Sun },
  { value: "system", label: "System", icon: Monitor },
];

/**
 * The signed-in user at the foot of the sidebar. Pressing it opens a menu (upwards, the width of
 * the sidebar, so it reads as a sheet inside the mobile drawer) with settings, theme and sign out.
 */
export function UserMenu({ onNavigate }: { onNavigate?: () => void }) {
  const me = useMe();
  const { mode, signOut } = useAuth();
  const { pref, setPref } = useTheme();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const menuId = useId();

  const items = () => [...(menu.current?.querySelectorAll<HTMLElement>("[data-menu-item]") ?? [])];
  const focusItem = (index: number) => {
    const all = items();
    if (all.length) all[(index + all.length) % all.length].focus();
  };

  const close = (refocus = true) => {
    setOpen(false);
    if (refocus) button.current?.focus();
  };

  // Open: focus the first item. Clicks outside close it.
  useEffect(() => {
    if (!open) return;
    focusItem(0);
    const onDown = (e: PointerEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", onDown);
    return () => document.removeEventListener("pointerdown", onDown);
  }, [open]);

  const onMenuKey = (e: KeyboardEvent) => {
    const all = items();
    const at = all.indexOf(document.activeElement as HTMLElement);
    if (e.key === "ArrowDown" || e.key === "ArrowRight") {
      e.preventDefault();
      focusItem(at + 1);
    } else if (e.key === "ArrowUp" || e.key === "ArrowLeft") {
      e.preventDefault();
      focusItem(at - 1);
    } else if (e.key === "Home") {
      e.preventDefault();
      focusItem(0);
    } else if (e.key === "End") {
      e.preventDefault();
      focusItem(all.length - 1);
    } else if (e.key === "Escape") {
      e.preventDefault();
      close();
    } else if (e.key === "Tab") {
      setOpen(false);
    }
  };

  const onButtonKey = (e: KeyboardEvent) => {
    if (e.key === "ArrowUp" || e.key === "ArrowDown") {
      e.preventDefault();
      setOpen(true);
    }
  };

  const itemClass =
    "flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-sm text-slate-700 outline-none hover:bg-slate-100 hover:text-slate-900 focus-visible:bg-slate-100 focus-visible:text-slate-900";

  return (
    <div ref={root} className="relative border-t border-slate-200 p-3">
      {open && (
        <div
          ref={menu}
          id={menuId}
          role="menu"
          aria-label="Account"
          onKeyDown={onMenuKey}
          className="animate-menu-up absolute right-3 bottom-full left-3 z-50 mb-2 rounded-xl bg-white p-1.5 shadow-xl ring-1 ring-slate-200"
        >
          <div className="px-2.5 pt-1.5 pb-2.5">
            <div className="text-sm font-medium break-words text-slate-900">{me.name}</div>
            {me.email && <div className="text-xs break-all text-slate-500">{me.email}</div>}
            <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
              <RoleBadge role={me.role} />
              {mode === "dev" && <Badge tone="amber">Dev</Badge>}
            </div>
          </div>
          <div className="my-1 border-t border-slate-200" role="separator" />
          <button
            type="button"
            role="menuitem"
            data-menu-item
            tabIndex={-1}
            className={itemClass}
            onClick={() => {
              close(false);
              onNavigate?.();
              navigate("/settings");
            }}
          >
            <Settings className="size-4 text-slate-500" aria-hidden />
            Settings
          </button>
          <div className="px-2.5 pt-2 pb-1 text-xs font-medium text-slate-500" id={`${menuId}-theme`}>
            Theme
          </div>
          <div
            role="group"
            aria-labelledby={`${menuId}-theme`}
            className="mx-1.5 mb-1.5 grid grid-cols-3 gap-1 rounded-lg bg-slate-100 p-1"
          >
            {THEMES.map((t) => (
              <button
                key={t.value}
                type="button"
                role="menuitemradio"
                aria-checked={pref === t.value}
                data-menu-item
                tabIndex={-1}
                onClick={() => setPref(t.value)}
                className={cn(
                  "flex items-center justify-center gap-1 rounded-md px-1.5 py-1.5 text-xs font-medium text-slate-600 outline-none transition-colors hover:text-slate-900 focus-visible:ring-2 focus-visible:ring-brand-600",
                  pref === t.value && "bg-white text-slate-900 shadow-sm ring-1 ring-slate-200",
                )}
              >
                <t.icon className="size-3.5" aria-hidden />
                {t.label}
              </button>
            ))}
          </div>
          <div className="my-1 border-t border-slate-200" role="separator" />
          <button
            type="button"
            role="menuitem"
            data-menu-item
            tabIndex={-1}
            className={itemClass}
            onClick={() => {
              setOpen(false);
              void signOut();
            }}
          >
            <LogOut className="size-4 text-slate-500" aria-hidden />
            Sign out
          </button>
        </div>
      )}
      <button
        ref={button}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        aria-label={`Account menu for ${me.name}`}
        title={me.name}
        onClick={() => setOpen((o) => !o)}
        onKeyDown={onButtonKey}
        className={cn(
          "flex w-full items-center gap-2.5 rounded-lg px-2 py-2 text-left transition-colors hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-600",
          open && "bg-slate-100",
        )}
      >
        <Avatar name={me.name} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-medium text-slate-900" data-testid="current-user">
            {me.name}
          </span>
          <span className="mt-0.5 flex flex-wrap items-center gap-1.5">
            <RoleBadge role={me.role} />
            {mode === "dev" && <Badge tone="amber">Dev</Badge>}
          </span>
        </span>
        <ChevronsUpDown className="size-4 shrink-0 text-slate-400" aria-hidden />
      </button>
    </div>
  );
}
