import { expect, type Page } from "@playwright/test";

export async function signInAs(page: Page, name: string) {
  await page.goto("/");
  await page.getByRole("button", { name: new RegExp(name) }).click();
  await expect(page.getByTestId("current-user")).toHaveText(name);
}

/** Open the account menu at the foot of the sidebar (the mobile drawer must already be open). */
export async function openUserMenu(page: Page) {
  await page.getByRole("button", { name: /^Account menu for/ }).click();
  await expect(page.getByRole("menu", { name: "Account" })).toBeVisible();
}

export async function signOut(page: Page) {
  await openUserMenu(page);
  await page.getByRole("menuitem", { name: "Sign out" }).click();
  await expect(page.getByText("Development sign-in")).toBeVisible();
}
