import { ShieldX } from "lucide-react";
import type { ReactNode } from "react";

import { useMe } from "../auth/useMe";
import { ROLE_LABEL, atLeast } from "../lib/roles";
import type { Role } from "../lib/types";
import { Card, EmptyState } from "./ui";

/** Renders children only for users with at least `role`. The API enforces the same rule. */
export function RequireRole({ role, children }: { role: Role; children: ReactNode }) {
  const me = useMe();
  if (atLeast(me.role, role)) return <>{children}</>;
  return (
    <Card>
      <EmptyState icon={ShieldX} title="You don't have access to this page">
        It needs the {ROLE_LABEL[role]} role. Ask a portal admin if you think you should have it.
      </EmptyState>
    </Card>
  );
}
