import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { EmailStatus, UnsentEmail } from "../../lib/types";
import { EmailPage } from "./EmailPage";

const api = vi.fn<(path: string, init?: RequestInit) => Promise<EmailStatus>>();
vi.mock("../../auth/useMe", () => ({ useApi: () => api }));

const email = (over: Partial<UnsentEmail>): UnsentEmail => ({
  id: 1,
  to: "uma.user@example.dev",
  subject: "OPS-1001 was resolved",
  created_at: new Date().toISOString(),
  attempts: 0,
  last_error: null,
  next_attempt_at: new Date().toISOString(),
  ...over,
});

const status = (items: UnsentEmail[], backend: EmailStatus["backend"] = "smtp"): EmailStatus => ({
  backend,
  sender: "portal@example.dev",
  unsent: items.length,
  items,
});

const show = () =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <EmailPage />
    </QueryClientProvider>,
  );

describe("EmailPage", () => {
  beforeEach(() => api.mockReset());

  it("lists what's stuck and tries it again", async () => {
    const inAnHour = new Date(Date.now() + 3_600_000).toISOString();
    api.mockResolvedValueOnce(
      status([
        email({ id: 2, attempts: 7, last_error: "ConnectionRefusedError", next_attempt_at: inAnHour }),
        email({ id: 1, attempts: 77, last_error: "550 no such mailbox", next_attempt_at: null }),
      ]),
    );
    show();
    expect(await screen.findByText("ConnectionRefusedError")).toBeInTheDocument();
    expect(screen.getByText("in 1 hour")).toBeInTheDocument();
    expect(screen.getByText("Gave up after 77 tries")).toBeInTheDocument();

    api.mockResolvedValueOnce(status([email({ id: 2 }), email({ id: 1 })]));
    await userEvent.click(screen.getByRole("button", { name: "Try again now" }));
    expect(api).toHaveBeenLastCalledWith("/api/admin/email/retry", { method: "POST" });
    expect(await screen.findAllByText("In a moment")).toHaveLength(2);
  });

  it("says so when everything has gone out", async () => {
    api.mockResolvedValueOnce(status([]));
    show();
    expect(await screen.findByText("Everything has been sent")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again now" })).toBeDisabled();
  });

  it("says so when email is switched off", async () => {
    api.mockResolvedValueOnce(status([], "log"));
    show();
    expect(await screen.findByText("Email is off")).toBeInTheDocument();
    expect(screen.queryByText("Everything has been sent")).not.toBeInTheDocument();
  });
});
