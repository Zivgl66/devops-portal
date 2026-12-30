import { expect, test } from "@playwright/test";

import { apiAs } from "./api";
import { signInAs } from "./helpers";

test("the queue can be narrowed to a service and a person", async ({ page, request }) => {
  const [admin, cole, uma] = await Promise.all(["admin", "contributor", "user"].map((p) => apiAs(request, p)));
  const tag = Date.now().toString(36);
  const [service, ada, coleUser] = await Promise.all([
    admin.post("/api/admin/services", { name: `Checkout ${tag}` }),
    admin.get("/api/me"),
    cole.get("/api/me"),
  ]);
  const open = async (title: string, inService: boolean, assignee?: { id: string }) => {
    const ticket = await uma.post("/api/tickets", {
      type: "problem",
      title: `${title} ${tag}`,
      fields: { environment: "staging", impact: "degraded" },
      service_id: inService ? service.id : null,
    });
    if (assignee) await admin.post(`/api/tickets/${ticket.key}/assign`, { assignee_id: assignee.id });
  };
  await Promise.all([
    open("Card payments time out", true, coleUser),
    open("Refunds fail", true, ada),
    open("Receipts are blank", true),
    open("Build agents are slow", false, coleUser),
  ]);

  await signInAs(page, "Cole Contributor");
  await page.goto("/queue?tab=open");
  const row = (title: string) => page.getByRole("row", { name: new RegExp(`${title} ${tag}`) });

  await page.getByLabel("Service").selectOption({ label: `Checkout ${tag}` });
  await expect(page.getByText("3 of 3 tickets")).toBeVisible();
  await expect(row("Card payments time out")).toContainText("Assigned to Cole Contributor");
  await expect(row("Refunds fail")).toContainText("Assigned to Ada Admin");
  await expect(row("Receipts are blank")).toContainText("Unassigned");

  await page.getByLabel("Assignee").selectOption({ label: "Cole Contributor" });
  await expect(page.getByText("1 of 1 ticket")).toBeVisible();
  await expect(row("Card payments time out")).toBeVisible();
  await page.reload(); // the filters are in the address, so a view can be bookmarked or shared
  await expect(row("Card payments time out")).toBeVisible();
  await expect(row("Refunds fail")).toHaveCount(0);

  // the other tabs already say who a ticket belongs to: only the service filter stays
  await page.getByRole("tab", { name: /Unassigned/ }).click();
  await expect(page.getByLabel("Assignee")).toHaveCount(0);
  await expect(row("Receipts are blank")).toBeVisible();
  await expect(page.getByText("1 of 1 ticket")).toBeVisible();

  await page.getByLabel("Search tickets").fill("nothing matches this");
  await expect(page.getByText("Nothing matches these filters.")).toBeVisible();
  await page.getByRole("button", { name: "Clear filters" }).click();
  await expect(page.getByLabel("Search tickets")).toHaveValue("");
  await expect(page.getByLabel("Service")).toHaveValue("");
  await expect(page.getByRole("button", { name: "Clear filters" })).toHaveCount(0);
});
