import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useApi, useMe } from "../auth/useMe";
import { Badge, Card, CardHeader, ErrorBanner, PageHeader, RoleBadge, Spinner } from "../components/ui";
import { type ThemePref, useTheme } from "../lib/theme";
import type { EmailPref } from "../lib/types";

export function SettingsPage() {
  const me = useMe();
  const api = useApi();
  const queryClient = useQueryClient();
  const prefs = useQuery({ queryKey: ["email-prefs"], queryFn: () => api<EmailPref[]>("/api/me/email-prefs") });
  const save = useMutation({
    mutationFn: (change: Record<string, boolean>) =>
      api<EmailPref[]>("/api/me/email-prefs", { method: "PUT", body: JSON.stringify({ prefs: change }) }),
    // flip the switch right away; put it back if saving fails
    onMutate: (change) => {
      const previous = queryClient.getQueryData<EmailPref[]>(["email-prefs"]);
      queryClient.setQueryData<EmailPref[]>(["email-prefs"], (old) =>
        old?.map((p) => (p.key in change ? { ...p, enabled: change[p.key] } : p)),
      );
      return { previous };
    },
    onError: (_err, _change, context) => queryClient.setQueryData(["email-prefs"], context?.previous),
    onSuccess: (data) => queryClient.setQueryData(["email-prefs"], data),
  });

  return (
    <>
      <PageHeader title="Settings" subtitle="Your profile and how the portal reaches you." />
      <div className="grid max-w-3xl gap-6">
        <AppearanceCard />
        <Card>
          <CardHeader title="Profile" />
          <dl className="grid gap-4 p-5 text-sm sm:grid-cols-2">
            <div>
              <dt className="text-xs font-medium tracking-wide text-slate-500 uppercase">Name</dt>
              <dd className="mt-1 text-slate-900">{me.name}</dd>
            </div>
            <div>
              <dt className="text-xs font-medium tracking-wide text-slate-500 uppercase">Email</dt>
              <dd className="mt-1 text-slate-900">{me.email ?? "—"}</dd>
            </div>
            <div>
              <dt className="text-xs font-medium tracking-wide text-slate-500 uppercase">Team</dt>
              <dd className="mt-1 text-slate-900">{me.team ?? "None"}</dd>
            </div>
            <div>
              <dt className="text-xs font-medium tracking-wide text-slate-500 uppercase">Role</dt>
              <dd className="mt-1">
                <RoleBadge role={me.role} />
              </dd>
            </div>
          </dl>
          <p className="border-t border-slate-100 px-5 py-3 text-xs text-slate-500">
            These come from your company account. Ask a portal admin if your team is wrong.
          </p>
        </Card>

        <Card>
          <CardHeader
            title="Email notifications"
            actions={me.features.email === "log" && <Badge tone="amber">Email sending is off on this server</Badge>}
          />
          <p className="px-5 pt-4 text-sm text-slate-600">
            The bell always shows everything. Choose what also comes by email.
          </p>
          {save.error && (
            <div className="px-5 pt-3">
              <ErrorBanner>{save.error.message}</ErrorBanner>
            </div>
          )}
          {prefs.isPending ? (
            <div className="p-5">
              <Spinner />
            </div>
          ) : (
            <ul className="divide-y divide-slate-100 p-2">
              {prefs.data?.map((p) => (
                <li key={p.key}>
                  <label className="relative flex cursor-pointer items-center justify-between gap-4 rounded-lg px-3 py-3 hover:bg-slate-50">
                    <span className="text-sm text-slate-800">{p.label}</span>
                    <input
                      type="checkbox"
                      role="switch"
                      checked={p.enabled}
                      onChange={(e) => save.mutate({ [p.key]: e.target.checked })}
                      className="peer sr-only"
                    />
                    <span
                      aria-hidden
                      className="relative h-6 w-11 shrink-0 rounded-full bg-slate-300 transition-colors peer-checked:bg-brand-600 peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-brand-600 after:absolute after:top-0.5 after:left-0.5 after:size-5 after:rounded-full after:bg-white after:shadow after:transition-transform peer-checked:after:translate-x-5"
                    />
                  </label>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </>
  );
}


const THEMES: { value: ThemePref; label: string; hint: string }[] = [
  { value: "dark", label: "Dark", hint: "The default" },
  { value: "light", label: "Light", hint: "Bright background" },
  { value: "system", label: "System", hint: "Follows your device" },
];

function AppearanceCard() {
  const { pref, setPref } = useTheme();
  return (
    <Card>
      <CardHeader title="Appearance" />
      <fieldset className="grid gap-3 p-5 sm:grid-cols-3">
        <legend className="sr-only">Theme</legend>
        {THEMES.map((t) => (
          <label
            key={t.value}
            className={
              "flex cursor-pointer items-start gap-3 rounded-lg p-3 ring-1 ring-inset " +
              (pref === t.value ? "bg-brand-50 ring-brand-400" : "ring-slate-200 hover:bg-slate-100")
            }
          >
            <input
              type="radio"
              name="theme"
              value={t.value}
              checked={pref === t.value}
              onChange={() => setPref(t.value)}
              className="mt-0.5 size-4 text-brand-700 focus:ring-brand-600"
            />
            <span className="text-sm">
              <span className="block font-medium text-slate-900">{t.label}</span>
              <span className="block text-xs text-slate-500">{t.hint}</span>
            </span>
          </label>
        ))}
      </fieldset>
    </Card>
  );
}
