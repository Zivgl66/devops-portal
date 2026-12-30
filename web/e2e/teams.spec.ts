import { expect, test } from "@playwright/test";

import { apiAs } from "./api";
import { signInAs } from "./helpers";

test("an admin renames a team and merges another one into it", async ({ page, request }) => {
  const admin = await apiAs(request, "admin");
  const tag = Date.now().toString(36);
  await admin.post("/api/admin/teams", { name: `Mobile ${tag}` });
  await admin.post("/api/admin/teams", { name: `Apps ${tag}` });

  await signInAs(page, "Ada Admin");
  await page.goto("/admin/users");
  const teams = page.getByRole("list", { name: "Teams" });
  const dialog = page.getByRole("dialog");

  await teams.getByRole("button", { name: `Rename Mobile ${tag}` }).click();
  await dialog.getByLabel("Name").fill(`Mobile apps ${tag}`);
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(teams.getByText(`Mobile apps ${tag}`)).toBeVisible();

  await teams.getByRole("button", { name: `Merge Apps ${tag} into another team` }).click();
  await expect(dialog.getByText("will then see each other's tickets")).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Merge teams" })).toBeDisabled();
  await dialog.getByLabel("Merge into").selectOption({ label: `Mobile apps ${tag}` });
  await dialog.getByRole("button", { name: "Merge teams" }).click();
  await expect(teams.getByText(`Apps ${tag}`, { exact: true })).toHaveCount(0);
  await expect(teams.getByText(`Mobile apps ${tag}`)).toBeVisible();
});
