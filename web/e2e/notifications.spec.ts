import { expect, test } from "@playwright/test";

import { FAKE_JIRA_URL, apiAs, mailTo } from "./api";
import { signInAs } from "./helpers";

// Phase 2 "done when": filing a P1 alerts the team by email and bell, the SLA countdown shows,
// and a breach notifies admins. A Jira issue can be created and its status shows on the ticket.

test.describe.configure({ mode: "serial" });

const P1 = (title: string) => ({
  type: "problem",
  title,
  priority: "P1",
  fields: { environment: "production", impact: "blocking" },
});

test("a P1 rings the team's bell live, emails them, and starts the SLA clock", async ({ browser, request }) => {
  const cole = await (await browser.newContext()).newPage();
  await signInAs(cole, "Cole Contributor");
  // start from an empty bell: past runs can leave more than 99 unread, which shows as "99+"
  const coleApi = await apiAs(request, "contributor");
  await coleApi.post("/api/notifications/read-all");
  await cole.reload();
  const before = ((await coleApi.get("/api/notifications")) as { unread: number }).unread;
  // the sidebar bell (a second one lives in the hidden mobile header)
  const bellCount = () => cole.getByTestId("bell-count").first();

  // Uma files a P1 in her own browser
  const uma = await (await browser.newContext()).newPage();
  await signInAs(uma, "Uma User");
  await uma.goto("/requests/new?type=problem");
  const title = `Prod API returns 502 ${Date.now()}`;
  await uma.getByLabel("Title").fill(title);
  await uma.getByLabel("Environment").selectOption("production");
  await uma.getByLabel("How bad is it?").selectOption("blocking");
  await uma.locator("label", { hasText: /^Critical/ }).click();
  await uma.getByRole("button", { name: "Send request" }).click();
  await expect(uma.getByRole("heading", { name: title })).toBeVisible();
  const key = uma.url().split("/").pop()!;

  // Cole's bell rings without a reload (server-sent events)
  await expect
    .poll(async () => Number((await bellCount().textContent({ timeout: 1000 }).catch(() => "0")) ?? 0), {
      timeout: 15_000,
    })
    .toBeGreaterThan(before);

  // ...and the worker emailed the team
  await expect
    .poll(() => mailTo(request, "cole.contributor@example.dev", key), { timeout: 30_000 })
    .toBeGreaterThan(0);

  // the notification leads to the ticket, where the SLA clock is running
  await cole.getByTestId("bell").first().click();
  await cole.getByRole("button", { name: new RegExp(`New P1 ticket ${key}`) }).click();
  await expect(cole.getByRole("heading", { name: title })).toBeVisible();
  const sla = cole.getByTestId("sla-card");
  await expect(sla.getByText("First response")).toBeVisible();
  await expect(sla.getByText(/\d+m left/).first()).toBeVisible();
  // the queue shows the countdown too
  await cole.goto("/queue?tab=open");
  await expect(cole.getByRole("row", { name: new RegExp(title) }).getByText(/Response · \d+m left/)).toBeVisible();
});

test("Jira: create an issue from a ticket and see its status", async ({ page, request }) => {
  const uma = await apiAs(request, "user");
  const ticket = await uma.post("/api/tickets", P1(`Needs Jira tracking ${Date.now()}`));

  await signInAs(page, "Cole Contributor");
  await page.goto(`/tickets/${ticket.key}`);
  const card = page.getByTestId("jira-card");
  await card.getByRole("button", { name: "Create issue" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByLabel("Project key")).toHaveValue("OPS");
  await dialog.getByRole("button", { name: "Create issue" }).click();

  const link = card.getByRole("link", { name: /OPS-\d+/ });
  await expect(link).toBeVisible();
  await expect(card.getByText("To Do")).toBeVisible();
  const jiraKey = (await link.textContent())!.trim();

  // someone moves the issue in Jira; the portal picks it up
  await request.post(`${FAKE_JIRA_URL}/fake/issues/${jiraKey}/status`, {
    data: { status: "In Progress", assignee: "Pat Platform" },
  });
  await card.getByRole("button", { name: "Refresh" }).click();
  await expect(card.getByText("In Progress")).toBeVisible();
  await expect(card.getByText("Assignee: Pat Platform")).toBeVisible();
  await expect(page.getByText(`moved from To Do to In Progress`)).toBeVisible();
});

test("people choose which emails they get", async ({ page, request }) => {
  await (await apiAs(request, "user2")).put("/api/me/email-prefs", { prefs: { status: true } });
  await signInAs(page, "Dan Data");
  await page.goto("/settings");
  const status = page.getByRole("switch", { name: /Status changes/ });
  const row = page.getByText("Status changes on my tickets and tickets I watch");
  await expect(status).toBeChecked();
  await row.click();
  await expect(status).not.toBeChecked();
  await page.reload();
  await expect(status).not.toBeChecked(); // saved
  await row.click();
  await expect(status).toBeChecked();
});

test("an SLA breach notifies the admins", async ({ request }) => {
  test.setTimeout(150_000);
  const ada = await apiAs(request, "admin");
  const original = (await ada.get("/api/sla-policies")) as { priority: string; response_minutes: number; resolution_minutes: number }[];
  const p1 = original.find((p) => p.priority === "P1")!;
  try {
    // a one-minute response target, so the breach happens while we watch
    await ada.put("/api/admin/sla-policies", [{ priority: "P1", response_minutes: 1, resolution_minutes: p1.resolution_minutes }]);
    const uma = await apiAs(request, "user");
    const ticket = await uma.post("/api/tickets", P1(`Will breach ${Date.now()}`));

    await expect
      .poll(
        async () => {
          const box = (await ada.get("/api/notifications?limit=50")) as { items: { title: string }[] };
          return box.items.some((n) => n.title === `SLA breached: ${ticket.key} missed its response target`);
        },
        { timeout: 120_000, intervals: [5_000] },
      )
      .toBe(true);
  } finally {
    await ada.put("/api/admin/sla-policies", [
      { priority: "P1", response_minutes: p1.response_minutes, resolution_minutes: p1.resolution_minutes },
    ]);
  }
});
