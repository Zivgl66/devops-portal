import { expect, test } from "@playwright/test";

import { apiAs } from "./api";
import { signInAs } from "./helpers";

test("a comment and a file posted by mistake can be taken back", async ({ page, request }) => {
  const uma = await apiAs(request, "user");
  const ticket = await uma.post("/api/tickets", {
    type: "problem",
    title: `Login fails ${Date.now()}`,
    fields: { environment: "staging", impact: "degraded" },
  });
  await signInAs(page, "Uma User");
  await page.goto(`/tickets/${ticket.key}`);
  const activity = page.getByRole("region", { name: "Activity" });
  const dialog = page.getByRole("dialog");

  await page.getByLabel("Comment", { exact: true }).fill("Not meant for this ticket");
  await page.getByRole("button", { name: "Comment", exact: true }).click();
  await expect(activity.getByText("Not meant for this ticket")).toBeVisible();
  await activity.getByRole("button", { name: "Remove this comment" }).click();
  await dialog.getByRole("button", { name: "Cancel" }).click(); // it asks first
  await expect(activity.getByText("Not meant for this ticket")).toBeVisible();
  await activity.getByRole("button", { name: "Remove this comment" }).click();
  await dialog.getByRole("button", { name: "Remove", exact: true }).click();
  await expect(activity.getByText("Not meant for this ticket")).toHaveCount(0);
  await expect(activity.getByText("Uma User removed a comment")).toBeVisible();

  await page.locator('input[type="file"]').setInputFiles({
    name: "notes.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("oops"),
  });
  await page.getByRole("button", { name: "Remove notes.txt" }).click();
  await dialog.getByRole("button", { name: "Remove", exact: true }).click();
  await expect(page.getByText("No files yet.")).toBeVisible();
  await expect(activity.getByText("Uma User removed the file notes.txt")).toBeVisible();
});
