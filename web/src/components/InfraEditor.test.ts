import { describe, expect, it } from "vitest";

import { describeInfra, fromDraft, toDraft } from "./InfraEditor";

const fields = {
  kubernetes: [
    { key: "connector", label: "Connector", required: false, array: false, help: "" },
    { key: "namespace", label: "Namespace", required: true, array: false, help: "" },
    { key: "deployment", label: "Deployment", required: false, array: false, help: "" },
  ],
  cloudwatch: [
    { key: "connector", label: "Connector", required: false, array: false, help: "" },
    { key: "log_groups", label: "Log groups", required: true, array: true, help: "" },
  ],
};

describe("infra draft", () => {
  it("round-trips arrays as comma-separated text", () => {
    const draft = toDraft({ cloudwatch: { log_groups: ["/a", "/b"] }, argocd: null });
    expect(draft).toEqual({ cloudwatch: { log_groups: "/a, /b" } });
    expect(fromDraft(draft, fields)).toEqual({ cloudwatch: { log_groups: ["/a", "/b"] } });
  });

  it("drops sections with only a connector picked and empty optional fields", () => {
    const out = fromDraft(
      { kubernetes: { connector: "prod", namespace: " shop ", deployment: "" }, cloudwatch: { connector: "aws" } },
      fields,
    );
    expect(out).toEqual({ kubernetes: { connector: "prod", namespace: "shop" } });
  });

  it("describes every mapped system", () => {
    expect(describeInfra({ kubernetes: { namespace: "shop" }, argocd: { app: "checkout-api" } })).toBe(
      "Kubernetes shop · Argo CD checkout-api",
    );
    expect(describeInfra({})).toBe("—");
  });
});
