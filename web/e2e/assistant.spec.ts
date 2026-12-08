import { expect, test } from "@playwright/test";

import { apiAs } from "./api";
import { signInAs, signOut } from "./helpers";

// Runs against the compose stack, where the llm connector points at scripts/fake_llm.py.
test("a fix approved for the knowledge base deflects the next request", async ({ page, request }) => {
  test.setTimeout(60_000); // the longest flow: a ticket, a fix, approval, then a second request
  const tag = `zephyr${Date.now().toString(36)}`;
  const fix = `Cleared the ${tag} build cache and raised the runner disk to 100 GB.`;

  // Uma reports a problem; Cole resolves it with a root cause and notes
  const uma = await apiAs(request, "user");
  const cole = await apiAs(request, "contributor");
  const ticket = await uma.post("/api/tickets", {
    type: "problem",
    title: `${tag} builds fail with no space left on device`,
    description: `Every ${tag} build fails on the shared runners with ENOSPC.`,
    priority: "P3",
    fields: { environment: "staging", impact: "degraded" },
  });
  const categories = (await cole.get("/api/resolution-categories")) as { id: string; name: string }[];
  await cole.post(`/api/tickets/${ticket.key}/transition`, { to: "in_progress" });
  await cole.post(`/api/tickets/${ticket.key}/transition`, {
    to: "resolved",
    resolution_category_id: categories.find((c) => c.name === "Fixed")!.id,
    root_cause: `The ${tag} build cache filled the runner disk.`,
    resolution_notes: fix,
  });

  // Cole reviews the worker's draft on the ticket page and approves it as shareable
  await signInAs(page, "Cole Contributor");
  await page.goto(`/tickets/${ticket.key}`);
  const kb = page.getByTestId("kb-card");
  await expect(kb.getByText("Draft: needs review")).toBeVisible({ timeout: 30_000 });
  await expect(kb.getByLabel("Fix")).toHaveValue(fix);
  await expect(kb.getByLabel(/Shareable with requesters/)).toBeChecked();
  await kb.getByRole("button", { name: "Approve" }).click();
  await expect(kb.getByText("In the knowledge base")).toBeVisible();
  await signOut(page);

  // Dan types a similar problem and sees the known fix before submitting
  await signInAs(page, "Dan Data");
  await page.goto("/requests/new?type=problem");
  await page.getByLabel("Title").fill(`${tag} builds fail: no space left on device`);
  const panel = page.getByTestId("known-fixes");
  await expect(panel.getByText("This looks like a known issue")).toBeVisible({ timeout: 15_000 });
  await expect(panel.getByText(fix)).toBeVisible();
  await panel.getByRole("button", { name: "This solved it" }).first().click();
  await expect(page.getByTestId("deflected")).toContainText("No ticket was opened");
  await signOut(page);

  // ...and it shows up as a deflection on the dashboard
  await signInAs(page, "Cole Contributor");
  await page.goto("/dashboard");
  const ai = page.getByTestId("ai-kpis");
  await expect(ai.getByText("Deflections")).toBeVisible();
  await expect(
    page.getByRole("cell", { name: `${tag} builds fail with no space left on device` }).first(),
  ).toBeVisible();
});

test("the chat answers from known fixes and turns into a ticket draft", async ({ page }) => {
  await signInAs(page, "Uma User");
  await page.getByRole("button", { name: "Ask the DevOps assistant" }).click();
  const panel = page.getByRole("region", { name: "DevOps assistant" });
  await panel.getByLabel("Message").fill("Our nightly reporting job cannot reach the warehouse");
  await panel.getByRole("button", { name: "Send" }).click();
  const answer = panel.locator('[data-role="assistant"]').nth(1);
  await expect(answer).not.toBeEmpty({ timeout: 15_000 });
  await expect(panel.getByRole("button", { name: "Helpful", exact: true })).toBeVisible();

  await panel.getByRole("button", { name: "Turn this into a ticket" }).click();
  await expect(page).toHaveURL(/\/requests\/new\?type=/);
  await expect(page.getByLabel("Title")).toHaveValue("Our nightly reporting job cannot reach the warehouse");
});

test("admins see connectors and can test them", async ({ page }) => {
  await signInAs(page, "Ada Admin");
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Connectors" }).click();
  const list = page.getByTestId("connectors");
  await expect(list.getByText("Managed in Git")).toHaveCount(11); // llm, cluster, and (fake_ops) Argo CD, Jenkins, Prometheus, Loki, ES, CloudWatch, IQ, Bitbucket, Azure DevOps
  await expect(list.getByText("In use").first()).toBeVisible();
  for (const button of await list.getByRole("button", { name: "Test connection" }).all()) await button.click();
  await expect(page.getByTestId("test-llm")).toContainText("Connection OK", { timeout: 20_000 });
  await expect(page.getByTestId("test-kubernetes")).toContainText("2 pods readable in shop", { timeout: 20_000 });
  await expect(page.getByTestId("test-argocd")).toContainText("1 applications", { timeout: 20_000 });
  await expect(page.getByTestId("test-jenkins")).toContainText("signed in as portal-agent", { timeout: 20_000 });
  await expect(page.getByTestId("test-prometheus")).toContainText("12 targets", { timeout: 20_000 });
  await expect(page.getByTestId("test-loki")).toContainText("5 labels", { timeout: 20_000 });
  await expect(page.getByTestId("test-elasticsearch")).toContainText("8.15.0", { timeout: 20_000 });
  await expect(page.getByTestId("test-cloudwatch")).toContainText("2 of the first 3 log groups", { timeout: 20_000 });
  await expect(page.getByTestId("test-nexus-iq")).toContainText("2 of 2 applications", { timeout: 20_000 });
  await expect(page.getByTestId("test-bitbucket")).toContainText("Bitbucket 8.19.1", { timeout: 20_000 });
  await expect(page.getByTestId("test-azure-devops")).toContainText("api 5.1", { timeout: 20_000 });
  // no Edit/Delete for a Git-managed connector
  await expect(list.getByRole("button", { name: "Edit" })).toHaveCount(0);
  // the whole map is visible, grouped by kind
  const source = page.getByTestId("category-source_control");
  await expect(source.getByRole("heading", { name: "Source control" })).toBeVisible();
  await expect(source.getByTestId("type-azure_devops")).toContainText("Add another");
  await expect(source.getByTestId("type-bitbucket")).toContainText("Add another");
  await expect(page.getByTestId("type-embeddings").getByRole("button", { name: /Add Embedding model/ })).toBeVisible();
});

test("a runbook added to memory is suggested to requesters", async ({ page }) => {
  const tag = `quokka${Date.now().toString(36)}`;
  await signInAs(page, "Ada Admin");
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Memory" }).click();
  await page.getByRole("button", { name: "Add to memory" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Title").fill(`${tag} queue consumers stall after a broker restart`);
  await dialog.getByLabel("Content").fill(`The ${tag} consumers keep stale broker connections after a restart.`);
  await dialog.getByLabel("What to do").fill(`Restart the ${tag} consumer deployment.`);
  await dialog.getByLabel(/Shareable with requesters/).check();
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText(`${tag} queue consumers stall after a broker restart`)).toBeVisible();
  await signOut(page);

  await signInAs(page, "Uma User");
  await page.goto("/requests/new?type=problem");
  await page.getByLabel("Title").fill(`${tag} consumers stall after the broker restart`);
  const panel = page.getByTestId("known-fixes");
  await expect(panel.getByText(`Restart the ${tag} consumer deployment.`)).toBeVisible({ timeout: 15_000 });
});
