import { expect, test, type Page } from "@playwright/test";

import { signInAs } from "./helpers";

// Phase 1 "done when": a User files a New Service request with its own form, a Contributor takes
// it, they talk in comments, it's closed with a reason, and the timeline shows all of it.

const sidebar = (page: Page) => page.locator("aside");

test("a request travels from a user to the DevOps team and back", async ({ browser }) => {
  test.setTimeout(60_000); // the longest flows: ~22 s while the other workers load the stack
  const uma = await (await browser.newContext()).newPage();
  const cole = await (await browser.newContext()).newPage();
  const title = `Set up payments-gateway ${Date.now()}`;

  // --- Uma files a "new service" request ---------------------------------------------------
  await signInAs(uma, "Uma User");
  await uma.getByRole("link", { name: /Request a new service/ }).click();
  await uma.getByLabel("Title").fill(title);
  await uma.getByLabel("Service name").fill("payments-gateway");
  await uma.getByLabel("What does it do?").fill("Takes card payments");
  await expect(uma.getByLabel("Database engine")).toHaveCount(0); // conditional, hidden for now
  await uma.locator("label", { hasText: /^Database$/ }).click();
  await uma.getByLabel("Database engine").selectOption("postgres");
  await uma.locator("label", { hasText: /^Staging$/ }).click();
  await uma.locator("label", { hasText: /^High/ }).click(); // priority P2
  await uma.getByRole("button", { name: "Send request" }).click();

  await expect(uma.getByText("Request sent.")).toBeVisible();
  await expect(uma.getByRole("heading", { name: title })).toBeVisible();
  const key = uma.url().split("/").pop()!;
  expect(key).toMatch(/^OPS-\d+$/);
  await expect(uma.getByText("PostgreSQL")).toBeVisible();

  // --- Cole finds it in the queue, takes it and asks a question ----------------------------
  await signInAs(cole, "Cole Contributor");
  await cole.goto("/queue");
  // the queue is sorted by urgency and old test runs leave P1s behind: look the ticket up
  await cole.getByLabel("Search tickets").fill(title);
  await cole.getByRole("link", { name: title }).click();
  await cole.getByRole("button", { name: "Take it" }).click();
  await expect(cole.getByText("took this ticket")).toBeVisible();
  await cole.getByRole("button", { name: "Start work" }).click();
  await expect(sidebar(cole).getByText("In progress").first()).toBeVisible();

  await cole.getByRole("button", { name: "Ask the requester…" }).click();
  await cole.getByLabel("What do you need from them?").fill("Which AWS account should the database live in?");
  await cole.getByRole("dialog").getByRole("button", { name: "Ask the requester" }).click();
  await expect(cole.getByText("Waiting on requester").first()).toBeVisible();

  await cole.getByLabel("Internal note").check();
  await cole.getByLabel("Comment", { exact: true }).fill("Probably payments-prod; check the quota first.");
  await cole.getByRole("button", { name: "Add note" }).click();
  await expect(cole.getByText("check the quota first")).toBeVisible();

  // --- Uma answers (and never sees the internal note) ---------------------------------------
  await uma.reload();
  await expect(uma.getByText("Which AWS account should the database live in?")).toBeVisible();
  await expect(uma.getByText("check the quota first")).toHaveCount(0);
  await expect(uma.getByText("The DevOps team is waiting for your answer.")).toBeVisible();
  await uma.getByLabel("Comment", { exact: true }).fill("The payments-prod account, please.");
  await uma.getByRole("button", { name: "Comment", exact: true }).click();
  await expect(uma.getByText("because the requester replied")).toBeVisible();

  // --- Cole resolves it with a category and root cause ---------------------------------------
  await cole.reload();
  await cole.getByRole("button", { name: "Resolve…" }).click();
  const dialog = cole.getByRole("dialog");
  await dialog.getByRole("button", { name: "Resolve" }).click();
  await expect(dialog.getByText("pick a resolution category")).toBeVisible(); // required
  await dialog.getByLabel("Resolution category").selectOption({ label: "Delivered" });
  await dialog.getByLabel("Root cause").fill("New service onboarding");
  await dialog.getByLabel("Note to the requester").fill("Repo, pipeline and RDS are ready.");
  await dialog.getByRole("button", { name: "Resolve" }).click();
  await expect(cole.getByText("Root cause · internal")).toBeVisible();

  // --- Uma confirms the fix ------------------------------------------------------------------
  await uma.reload();
  await expect(uma.getByText("Repo, pipeline and RDS are ready.")).toBeVisible();
  await expect(uma.getByText("Root cause · internal")).toHaveCount(0);
  await uma.getByRole("button", { name: "Confirm it's fixed" }).click();
  await expect(uma.getByText("This ticket is done.")).toBeVisible();

  // --- the timeline tells the story ------------------------------------------------------------
  const activity = uma.getByRole("region", { name: "Activity" });
  for (const line of [
    "opened this ticket",
    "took this ticket",
    "to In progress",
    "resolved it as Delivered",
    "to Closed",
  ]) {
    await expect(activity.getByText(line).first()).toBeVisible();
  }
});
