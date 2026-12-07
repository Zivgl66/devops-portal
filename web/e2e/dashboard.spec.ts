import { expect, test } from "@playwright/test";

import { apiAs } from "./api";
import { signInAs } from "./helpers";

test("the dashboard renders metrics, filters and CSV export", async ({ page, request }) => {
  // make sure there is at least one opened and one resolved ticket in the default range
  const uma = await apiAs(request, "user");
  const cole = await apiAs(request, "contributor");
  const ticket = await uma.post("/api/tickets", {
    type: "problem",
    title: `Dashboard smoke ${Date.now()}`,
    priority: "P2",
    fields: { environment: "staging", impact: "degraded" },
  });
  const categories = (await cole.get("/api/resolution-categories")) as { id: string; name: string }[];
  await cole.post(`/api/tickets/${ticket.key}/transition`, { to: "in_progress" });
  const resolved = await cole.post(`/api/tickets/${ticket.key}/transition`, {
    to: "resolved",
    resolution_category_id: categories.find((c) => c.name === "Fixed")!.id,
    root_cause: "Smoke test root cause",
  });
  expect(resolved.status).toBe("resolved");

  await signInAs(page, "Cole Contributor");
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Dashboard" }).click();
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();

  const kpis = page.getByTestId("kpis");
  await expect(kpis.getByText("Opened")).toBeVisible();
  await expect(kpis.getByText("Response SLA met")).toBeVisible();
  // numbers, not the loading ellipsis
  await expect(kpis.locator("div.text-2xl").first()).toHaveText(/^\d+$/);

  for (const id of ["chart-volume", "chart-backlog", "chart-categories", "chart-sla", "chart-load"]) {
    await expect(page.getByTestId(id).locator("svg.recharts-surface").first()).toBeVisible();
  }
  await expect(page.getByRole("cell", { name: new RegExp(ticket.key) }).first()).toBeVisible();

  // filters live in the URL
  const filters = page.getByTestId("dashboard-filters");
  await filters.getByLabel("Priority").selectOption("P2");
  await expect(page).toHaveURL(/priority=P2/);
  await filters.getByLabel("Date range").selectOption("7");
  await expect(page).toHaveURL(/from=\d{4}-\d{2}-\d{2}/);
  // the chart redraws for the new range: its first day is six days ago
  const firstDay = new Date(Date.now() - 6 * 86_400_000).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
  await expect(page.getByTestId("chart-volume").getByText(firstDay, { exact: true })).toBeVisible();
  await filters.getByRole("button", { name: "Clear filters" }).click();
  await expect(page).not.toHaveURL(/priority=/);

  // CSV export of the ticket set
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export tickets" }).click();
  const file = await download;
  expect(file.suggestedFilename()).toMatch(/^dashboard-tickets-\d{4}-\d{2}-\d{2}-to-.*\.csv$/);
  const path = await file.path();
  const { readFile } = await import("node:fs/promises");
  const csv = await readFile(path, "utf-8");
  expect(csv).toContain("key,title,type,status,priority");
  expect(csv).toContain(ticket.key);
});

test("the dashboard is for the DevOps team only", async ({ page, request }) => {
  await signInAs(page, "Uma User");
  await page.goto("/dashboard");
  await expect(page.getByText("You don't have access to this page")).toBeVisible();
  const uma = await apiAs(request, "user");
  const res = await uma.get("/api/dashboard/volume");
  expect(res.detail).toMatch(/requires contributor/);
});
