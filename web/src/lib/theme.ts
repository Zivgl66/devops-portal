import { useSyncExternalStore } from "react";

/** dark (the default) | light | system (follows prefers-color-scheme). public/theme-boot.js
 * applies the stored choice before React renders; this module changes it at runtime and lets
 * every component (settings, the sidebar toggle, charts) see the same value. */
export type ThemePref = "dark" | "light" | "system";
export type Theme = "dark" | "light";

const KEY = "portal-theme";

export function storedTheme(): ThemePref {
  try {
    const v = localStorage.getItem(KEY);
    return v === "light" || v === "system" || v === "dark" ? v : "dark";
  } catch {
    return "dark";
  }
}

export function resolveTheme(pref: ThemePref, prefersDark: boolean): Theme {
  if (pref === "system") return prefersDark ? "dark" : "light";
  return pref;
}

function systemDark(): boolean {
  return typeof window.matchMedia === "function" && window.matchMedia("(prefers-color-scheme: dark)").matches;
}

let state: { pref: ThemePref; theme: Theme } = (() => {
  const pref = storedTheme();
  return { pref, theme: resolveTheme(pref, systemDark()) };
})();
const listeners = new Set<() => void>();

function apply() {
  document.documentElement.dataset.theme = state.theme;
  listeners.forEach((l) => l());
}

export function setThemePref(pref: ThemePref) {
  try {
    localStorage.setItem(KEY, pref);
  } catch {
    // storage blocked: the choice lasts for this page only
  }
  state = { pref, theme: resolveTheme(pref, systemDark()) };
  apply();
}

if (typeof window !== "undefined" && typeof window.matchMedia === "function") {
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener?.("change", () => {
    if (state.pref !== "system") return;
    state = { pref: "system", theme: resolveTheme("system", systemDark()) };
    apply();
  });
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** The stored preference, the theme in effect, and a setter that stores and applies it. */
export function useTheme() {
  const snapshot = useSyncExternalStore(subscribe, () => state);
  return { ...snapshot, setPref: setThemePref };
}
