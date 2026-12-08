import { expect, test } from "@playwright/test";

import { apiAs } from "./api";
import { signInAs, signOut } from "./helpers";

// Runs against the compose stack (and kind): the llm connector points at scripts/fake_llm.py, the
// kubernetes connector at a cluster with namespace "shop" (checkout-api crash-looping) and argocd at
// scripts/fake_ops.py (so is jenkins).
test("the diagnosis agent investigates a ticket and its result can be shared", async ({ page, request }) => {
  test.setTimeout(60_000); // the longest flows: ~22 s while the other workers load the stack
  const tag = Date.now().toString(36);
  const ada = await apiAs(request, "admin");
  await ada.put("/api/admin/agent", { enabled: true });
  const service = await ada.post("/api/admin/services", {
    name: `checkout-api ${tag}`,
    infra: {
      kubernetes: { namespace: "shop", deployment: "checkout-api", label_selector: "app=checkout-api" },
      argocd: { app: "checkout-api" },
      jenkins: { job: "shop/checkout-api/main" },
      prometheus: { selector: 'namespace="shop",app="checkout-api"' },
      loki: { selector: '{namespace="shop",app="checkout-api"}' },
      elasticsearch: { index: "logs-shop-*" },
      cloudwatch: { log_groups: ["/ecs/shop/checkout-api"] },
    },
  });
  const uma = await apiAs(request, "user");
  const ticket = await uma.post("/api/tickets", {
    type: "problem",
    title: `Checkout ${tag} returns 503`,
    description: "Every checkout fails since this morning.",
    priority: "P2",
    service_id: service.id,
    fields: { environment: "production", impact: "degraded" },
  });

  await signInAs(page, "Cole Contributor");
  await page.goto(`/tickets/${ticket.key}`);
  const card = page.getByTestId("diagnosis-card");
  await card.getByRole("button", { name: "Run diagnosis" }).click();

  // the worker picks it up and the steps appear live
  const steps = card.getByTestId("agent-steps");
  await expect(steps.getByText("Listed pods: shop · app=checkout-api")).toBeVisible({ timeout: 30_000 });
  await expect(card.getByText("Done")).toBeVisible({ timeout: 30_000 });
  await expect(steps.getByText(/Read container logs: shop · checkout-api-.* · previous run/)).toBeVisible();
  await expect(steps.getByText("Checked the Argo CD app")).toBeVisible();
  await expect(steps.getByText("Checked the Jenkins build")).toBeVisible();
  await expect(steps.getByText("Checked firing alerts")).toBeVisible();
  await expect(steps.getByText(/Searched Loki logs/)).toBeVisible();
  await expect(steps.getByText(/Searched Elasticsearch/)).toBeVisible();
  await expect(steps.getByText(/Queried CloudWatch Logs/)).toBeVisible();
  await expect(card.getByTestId("agent-result")).toContainText("drop PAYMENTS_API_URL");
  await expect(card.getByTestId("agent-result")).toContainText("Degraded");
  const result = card.getByTestId("agent-result");
  await expect(result.getByText("Likely root cause")).toBeVisible();
  await expect(result).toContainText("PAYMENTS_API_URL");

  // the log line with a password was redacted before anyone saw it
  await steps.getByText(/Read container logs/).click();
  // (CloudWatch returns the same line, redacted as well)
  await expect(steps.getByText(/postgres:\/\/\[REDACTED\]@db/).first()).toBeVisible();
  await expect(page.getByText(/postgres:\/\/checkout:/)).toHaveCount(0);

  // the result is also an internal note on the ticket
  await expect(page.getByRole("region", { name: "Activity" }).getByText(/Diagnosis agent/)).toBeVisible();

  await card.getByRole("button", { name: "Helpful", exact: true }).click();
  await expect(card.getByRole("button", { name: "Helpful", exact: true })).toHaveAttribute("aria-pressed", "true");
  await card.getByRole("button", { name: "Share with requester" }).click();
  const share = card.getByLabel(/Public comment to the requester/);
  await expect(share).toHaveValue(/What we found:/);
  await share.fill(`We found the cause (${tag}): a missing setting. Fix rolling out now.`);
  await card.getByRole("button", { name: "Post comment" }).click();
  await expect(card.getByText("Shared with the requester")).toBeVisible();

  await page.goto("/diagnosis");
  await expect(page.getByRole("link", { name: ticket.key })).toBeVisible();
  await signOut(page);

  // the requester sees the shared comment, not the card or the internal note
  await signInAs(page, "Uma User");
  await page.goto(`/tickets/${ticket.key}`);
  await expect(page.getByText(`We found the cause (${tag})`)).toBeVisible();
  await expect(page.getByTestId("diagnosis-card")).toHaveCount(0);
  await expect(page.getByText(/Diagnosis agent/)).toHaveCount(0);
});

test("the kill switch stops new runs", async ({ page, request }) => {
  const ada = await apiAs(request, "admin");
  const uma = await apiAs(request, "user");
  const ticket = await uma.post("/api/tickets", {
    type: "problem",
    title: `Kill switch check ${Date.now().toString(36)}`,
    priority: "P4",
    fields: { environment: "staging", impact: "degraded" },
  });
  await signInAs(page, "Ada Admin");
  await page.goto("/diagnosis");
  try {
    await page.getByRole("button", { name: "Switch off" }).click();
    await expect(page.getByText("Switched off")).toBeVisible();
    await page.goto(`/tickets/${ticket.key}`);
    const card = page.getByTestId("diagnosis-card");
    await expect(card.getByText("An admin has switched the diagnosis agent off.")).toBeVisible();
    await expect(card.getByRole("button", { name: "Run diagnosis" })).toBeDisabled();
  } finally {
    await ada.put("/api/admin/agent", { enabled: true }); // never leave the stack switched off
  }
});

test("a CVE ticket is triaged with Jenkins and Nexus IQ", async ({ page, request }) => {
  const tag = Date.now().toString(36);
  const ada = await apiAs(request, "admin");
  await ada.put("/api/admin/agent", { enabled: true });
  const service = await ada.post("/api/admin/services", {
    name: `checkout-api cve ${tag}`,
    infra: { jenkins: { job: "shop/checkout-api/main" }, nexus_iq: { application: "checkout-api" } },
  });
  const uma = await apiAs(request, "user");
  const ticket = await uma.post("/api/tickets", {
    type: "problem",
    title: `Nexus IQ marks checkout-api unstable: critical CVE (${tag})`,
    description: "The build is UNSTABLE on the Nexus IQ stage.",
    priority: "P3",
    service_id: service.id,
    fields: { environment: "production", impact: "degraded" },
  });

  await signInAs(page, "Cole Contributor");
  await page.goto(`/tickets/${ticket.key}`);
  const card = page.getByTestId("diagnosis-card");
  await card.getByRole("button", { name: "Run diagnosis" }).click();
  await expect(card.getByText("Done")).toBeVisible({ timeout: 30_000 });
  const steps = card.getByTestId("agent-steps");
  await expect(steps.getByText("Read the Jenkins console")).toBeVisible();
  await expect(steps.getByText("Read the Nexus IQ report")).toBeVisible();
  const result = card.getByTestId("agent-result");
  await expect(result).toContainText("CVE-2021-44228, CVE-2021-45046: developer");
  await expect(result).toContainText("CVE-2023-0286: devops");
  await expect(result).toContainText("sonatype-2022-4521: security");
});

test("a proposed PR waits for approval, opens from the agent's branch and can be undone", async ({
  page,
  request,
}) => {
  const tag = Date.now().toString(36);
  const ada = await apiAs(request, "admin");
  await ada.put("/api/admin/agent", { enabled: true });
  const service = await ada.post("/api/admin/services", {
    name: `checkout-api changes ${tag}`,
    infra: {
      bitbucket: { project: "SHOP", repo: "checkout-api" },
      jenkins: { job: "shop/checkout-api/main" },
    },
  });
  const uma = await apiAs(request, "user");
  const ticket = await uma.post("/api/tickets", {
    type: "problem",
    title: `Checkout ${tag} lost PAYMENTS_API_URL, please redeploy`,
    description: "Every checkout fails since the last deploy.",
    priority: "P2",
    service_id: service.id,
    fields: { environment: "production", impact: "degraded" },
  });

  await signInAs(page, "Cole Contributor");
  await page.goto(`/tickets/${ticket.key}`);
  const card = page.getByTestId("diagnosis-card");
  await card.getByRole("button", { name: "Run diagnosis" }).click();
  await expect(card.getByText("Done").first()).toBeVisible({ timeout: 30_000 });
  await expect(card.getByTestId("agent-steps").getByText("Proposed a Bitbucket pull request")).toBeVisible();

  // nothing happened yet: both changes wait for a person
  const changes = card.getByTestId("agent-action");
  await expect(changes).toHaveCount(2);
  const pr = changes.filter({ hasText: "pull request" });
  const run = changes.filter({ hasText: "Jenkins job" });
  await expect(pr.getByText("Waiting for approval")).toBeVisible();
  await expect(pr.getByText(/^portal-agent\//)).toBeVisible();
  await pr.getByText("1 file(s)").click();
  await expect(pr.getByText("PAYMENTS_API_URL: https://payments.internal.example/api")).toBeVisible();

  await run.getByRole("button", { name: "Reject" }).click();
  await expect(run.getByText("Rejected", { exact: true })).toBeVisible();

  await pr.getByRole("button", { name: "Approve" }).click();
  await expect(pr.getByText("decided by Cole Contributor")).toBeVisible({ timeout: 20_000 });
  await expect(pr.getByRole("link", { name: "Open pull request" })).toHaveAttribute(
    "href",
    /\/projects\/SHOP\/repos\/checkout-api\/pull-requests\/\d+$/,
  );
  await pr.getByRole("button", { name: "Undo" }).click();
  await expect(pr.getByText("Undone", { exact: true })).toBeVisible({ timeout: 20_000 });
  await expect(pr.getByText(/declined pull request #\d+; deleted branch portal-agent\//)).toBeVisible();

  // and the timeline records each decision
  const activity = page.getByRole("region", { name: "Activity" });
  await expect(activity.getByText(/Cole Contributor approved change #\d+/)).toBeVisible();
  await expect(activity.getByText(/Cole Contributor undid change #\d+/)).toBeVisible();
  await expect(activity.getByText(/Cole Contributor rejected change #\d+/)).toBeVisible();
});
