import { expect, test } from "@playwright/test";

import { signInAs, signOut } from "./helpers";

test("admin sees every section and the users list", async ({ page }) => {
  await signInAs(page, "Ada Admin");
  await expect(page.getByRole("heading", { name: "Welcome, Ada" })).toBeVisible();

  const nav = page.getByRole("navigation", { name: "Main" });
  for (const link of ["Queue", "Dashboard", "Ticket types", "Services", "Resolution categories"]) {
    await expect(nav.getByRole("link", { name: link })).toBeVisible();
  }
  await nav.getByRole("link", { name: "Users & teams" }).click();
  await expect(page.getByRole("heading", { name: "Users & teams" })).toBeVisible();
  await expect(page.getByRole("cell", { name: /Ada Admin/ })).toBeVisible();
  await signOut(page);
});

test("a plain user only gets the client pages", async ({ page }) => {
  await signInAs(page, "Uma User");
  await expect(page.getByText("Team Payments").first()).toBeVisible();

  const nav = page.getByRole("navigation", { name: "Main" });
  await expect(nav.getByRole("link", { name: "My tickets" })).toBeVisible();
  for (const link of ["Queue", "Dashboard", "Users & teams", "Ticket types"]) {
    await expect(nav.getByRole("link", { name: link })).toHaveCount(0);
  }

  // typing the URL doesn't help either
  await page.goto("/admin/users");
  await expect(page.getByText("You don't have access to this page")).toBeVisible();
  await signOut(page);
});

test("request type cards lead to their form", async ({ page }) => {
  await signInAs(page, "Cole Contributor");
  await page.getByRole("link", { name: /Request a new service/ }).click();
  await expect(page).toHaveURL(/\/requests\/new\?type=new-service/);
  await expect(page.getByRole("heading", { name: "Request a new service" })).toBeVisible();
  await expect(page.getByLabel("Service name")).toBeVisible();
});
