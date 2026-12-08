import { expect, test } from "@playwright/test";

import { openUserMenu, signInAs, signOut } from "./helpers";

test("the account menu switches theme, opens settings and signs out", async ({ page }) => {
  await signInAs(page, "Cole Contributor");
  const html = page.locator("html");

  await openUserMenu(page);
  const menu = page.getByRole("menu", { name: "Account" });
  await expect(menu.getByText("Cole Contributor")).toBeVisible();
  await expect(menu.getByText("Contributor", { exact: true })).toBeVisible();

  // theme: a three-way choice, remembered across reloads
  await menu.getByRole("menuitemradio", { name: "Light" }).click();
  await expect(menu.getByRole("menuitemradio", { name: "Light" })).toHaveAttribute("aria-checked", "true");
  await expect(html).toHaveAttribute("data-theme", "light");
  await menu.getByRole("menuitemradio", { name: "Dark" }).click();
  await expect(html).toHaveAttribute("data-theme", "dark");
  await page.reload();
  await expect(html).toHaveAttribute("data-theme", "dark");

  // settings
  await openUserMenu(page);
  await page.getByRole("menuitem", { name: "Settings" }).click();
  await expect(page).toHaveURL(/\/settings$/);
  await expect(page.getByRole("menu")).toHaveCount(0);

  await signOut(page);
});

test("the account menu works from the keyboard", async ({ page }) => {
  await signInAs(page, "Uma User");
  const trigger = page.getByRole("button", { name: /^Account menu for/ });
  await trigger.focus();
  await page.keyboard.press("Enter");
  const menu = page.getByRole("menu", { name: "Account" });
  await expect(menu).toBeVisible();
  await expect(trigger).toHaveAttribute("aria-expanded", "true");
  await expect(menu.getByRole("menuitem", { name: "Settings" })).toBeFocused();

  await page.keyboard.press("ArrowDown");
  await expect(menu.getByRole("menuitemradio", { name: "Dark" })).toBeFocused();
  await page.keyboard.press("End");
  await expect(menu.getByRole("menuitem", { name: "Sign out" })).toBeFocused();
  await page.keyboard.press("ArrowDown"); // wraps
  await expect(menu.getByRole("menuitem", { name: "Settings" })).toBeFocused();

  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0);
  await expect(trigger).toBeFocused();

  // a click outside closes it too
  await page.keyboard.press("Space");
  await expect(menu).toBeVisible();
  await page.getByRole("main").click({ position: { x: 10, y: 10 } });
  await expect(menu).toHaveCount(0);
});

test("on a phone the account menu lives in the drawer", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await page.getByRole("button", { name: /Ada Admin/ }).click();
  await page.getByRole("button", { name: "Open menu" }).first().click();
  await expect(page.getByTestId("current-user").filter({ visible: true })).toHaveText("Ada Admin");
  await openUserMenu(page);
  const menu = page.getByRole("menu", { name: "Account" });
  const box = (await menu.boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.y).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(390);
  await menu.getByRole("menuitem", { name: "Sign out" }).click();
  await expect(page.getByText("Development sign-in")).toBeVisible();
});
