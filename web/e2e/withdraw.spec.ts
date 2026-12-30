import { expect, test } from "@playwright/test";

import { apiAs } from "./api";
import { signInAs } from "./helpers";

test("a requester closes a ticket they no longer need", async ({ page, request }) => {
  const uma = await apiAs(request, "user");
  const ticket = await uma.post("/api/tickets", {
    type: "problem",
    title: `Slow builds ${Date.now()}`,
    fields: { environment: "staging", impact: "minor" },
  });
  await signInAs(page, "Uma User");
  await page.goto(`/tickets/${ticket.key}`);

  await page.getByRole("button", { name: "I no longer need this…" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Anything the team should know?").fill("A restart fixed it");
  await dialog.getByRole("button", { name: "Close ticket" }).click();

  const activity = page.getByRole("region", { name: "Activity" });
  await expect(activity.getByText("Uma User closed it because it's no longer needed")).toBeVisible();
  await expect(activity.getByText("A restart fixed it")).toBeVisible();
  await expect(page.getByText("This ticket is done.")).toBeVisible();
});
