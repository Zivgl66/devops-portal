import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import { MeContext } from "../auth/useMe";
import type { Me } from "../lib/types";
import { RichText } from "./RichText";

const me: Me = {
  id: "1",
  name: "Test Person",
  email: null,
  role: "user",
  team: null,
  permissions: { work_tickets: false, view_dashboard: false, administer: false },
  features: { jira: false, email: "log", ticket_prefix: "OPS" },
};

const show = (text: string) =>
  render(
    <MemoryRouter>
      <MeContext.Provider value={me}>
        <RichText text={text} />
      </MeContext.Provider>
    </MemoryRouter>,
  );

describe("RichText", () => {
  it("opens web links in a new tab and tickets in the portal", () => {
    show("Like OPS-1042, see https://ci.example.com/job/12.");
    const web = screen.getByRole("link", { name: "https://ci.example.com/job/12" });
    expect(web).toHaveAttribute("href", "https://ci.example.com/job/12");
    expect(web).toHaveAttribute("target", "_blank");
    expect(web).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.getByRole("link", { name: "OPS-1042" })).toHaveAttribute("href", "/tickets/OPS-1042");
  });

  it("never turns text into HTML", () => {
    const { container } = show("<img src=x onerror=alert(1)> `<b>code</b>`\n```\n<script>1</script>\n```");
    expect(container.querySelector("img, script, b")).toBeNull();
    expect(container.querySelector("pre")).toHaveTextContent("<script>1</script>");
  });
});
