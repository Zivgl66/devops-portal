import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { describeEvent } from "./TicketPage";

function line(data: Record<string, unknown>): string | null {
  const item = { kind: "event" as const, id: "1", created_at: "2026-01-01T00:00:00Z", internal: false };
  return render(<>{describeEvent({ ...item, actor: null, type: "status_changed", data })}</>).container.textContent;
}

describe("the timeline", () => {
  it("says why a ticket moved by itself", () => {
    expect(line({ from: "resolved", to: "closed", auto: "no reply" })).toBe(
      "The portal closed it because nobody reopened it",
    );
    expect(line({ from: "waiting_on_user", to: "in_progress", auto: "requester replied" })).toBe(
      "Moved to In progress because the requester replied",
    );
  });
});
