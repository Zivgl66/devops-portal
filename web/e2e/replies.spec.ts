import { expect, test } from "@playwright/test";

import { apiAs } from "./api";
import { signInAs } from "./helpers";

test("a reply on a rejected ticket reaches whoever rejected it", async ({ browser, request }) => {
  const uma = await apiAs(request, "user");
  const cole = await apiAs(request, "contributor");
  const ticket = await uma.post("/api/tickets", {
    type: "problem",
    title: `Staging is down ${Date.now()}`,
    fields: { environment: "staging", impact: "blocking" },
  });
  await cole.post(`/api/tickets/${ticket.key}/transition`, { to: "rejected", comment: "We don't support staging" });

  const page = await (await browser.newContext()).newPage();
  await signInAs(page, "Uma User");
  await page.goto(`/tickets/${ticket.key}`);
  await expect(page.getByText("The DevOps team is told about your comment")).toBeVisible();
  await page.getByLabel("Comment", { exact: true }).fill("But it blocks our release");
  await page.getByRole("button", { name: "Comment", exact: true }).click();
  await expect(page.getByRole("region", { name: "Activity" }).getByText("But it blocks our release")).toBeVisible();

  const team = await (await browser.newContext()).newPage();
  await signInAs(team, "Cole Contributor");
  await team.getByTestId("bell").first().click();
  await team.getByRole("button", { name: `Uma User replied on ${ticket.key}, which is rejected` }).click();
  await expect(team.getByRole("heading", { name: ticket.title })).toBeVisible();
});
