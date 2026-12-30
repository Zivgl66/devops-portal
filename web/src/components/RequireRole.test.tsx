import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { MeContext } from "../auth/useMe";
import type { Me, Role } from "../lib/types";
import { RequireRole } from "./RequireRole";

function meWith(role: Role): Me {
  return {
    id: "1",
    name: "Test Person",
    email: null,
    role,
    team: null,
    permissions: { work_tickets: false, view_dashboard: false, administer: false },
    features: { jira: false, email: "log", ticket_prefix: "OPS" },
  };
}

function renderAs(role: Role, required: Role) {
  return render(
    <MeContext.Provider value={meWith(role)}>
      <RequireRole role={required}>
        <p>secret stuff</p>
      </RequireRole>
    </MeContext.Provider>,
  );
}

describe("RequireRole", () => {
  it("shows content to a user with enough role", () => {
    renderAs("admin", "contributor");
    expect(screen.getByText("secret stuff")).toBeInTheDocument();
  });

  it("blocks a user without the role", () => {
    renderAs("user", "admin");
    expect(screen.queryByText("secret stuff")).not.toBeInTheDocument();
    expect(screen.getByText("You don't have access to this page")).toBeInTheDocument();
  });
});
