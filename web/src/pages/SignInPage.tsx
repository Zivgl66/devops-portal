import { ArrowRight } from "lucide-react";
import { useState } from "react";

import { useAuth } from "../auth/AuthContext";
import { Badge, BrandMark, Button, Card, FullPage, RoleBadge } from "../components/ui";
import { roleFromAppRoles } from "../lib/roles";

export function SignInPage() {
  const { mode } = useAuth();
  return (
    <FullPage>
      <div className="w-full max-w-md">
        <div className="mb-8 flex flex-col items-center text-center">
          <BrandMark className="mb-4 size-12" />
          <h1 className="text-2xl font-semibold tracking-tight">DevOps Portal</h1>
          <p className="mt-1 text-sm text-slate-600">
            Report problems and request changes from the DevOps team.
          </p>
        </div>
        {mode === "dev" ? <DevSignIn /> : <EntraSignIn />}
      </div>
    </FullPage>
  );
}

function EntraSignIn() {
  const { signIn } = useAuth();
  const [busy, setBusy] = useState(false);
  return (
    <Card className="p-6">
      <Button
        className="w-full py-2.5"
        disabled={busy}
        onClick={() => {
          setBusy(true);
          void signIn().catch(() => setBusy(false));
        }}
      >
        Sign in with your company account
      </Button>
      <p className="mt-3 text-center text-xs text-slate-500">You'll be sent to Microsoft to sign in.</p>
    </Card>
  );
}

function DevSignIn() {
  const { personas, signIn } = useAuth();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  return (
    <Card>
      <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
        <div>
          <h2 className="text-sm font-semibold">Development sign-in</h2>
          <p className="text-xs text-slate-500">Pick who to be. No Entra needed.</p>
        </div>
        <Badge tone="amber">Dev mode</Badge>
      </div>
      <ul className="divide-y divide-slate-100">
        {personas.map((p) => (
          <li key={p.key}>
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => {
                setBusy(p.key);
                setError(null);
                signIn(p.key).catch((e: unknown) => {
                  setError(e instanceof Error ? e.message : "Sign-in failed");
                  setBusy(null);
                });
              }}
              className="group flex w-full items-center gap-3 px-5 py-3.5 text-left transition-colors hover:bg-slate-50 disabled:opacity-60"
            >
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-medium text-slate-900">{p.name}</span>
                  <RoleBadge role={roleFromAppRoles(p.roles)} />
                </div>
                <div className="truncate text-xs text-slate-500">
                  {p.email} · {p.department}
                </div>
              </div>
              <ArrowRight
                className="size-4 text-slate-300 transition-colors group-hover:text-brand-700"
                aria-hidden
              />
            </button>
          </li>
        ))}
      </ul>
      {error && <p className="border-t border-slate-200 px-5 py-3 text-sm text-rose-700">{error}</p>}
    </Card>
  );
}
