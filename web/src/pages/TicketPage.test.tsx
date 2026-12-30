import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { ActivityItem } from "../lib/types";
import { describeEvent } from "./TicketPage";

function line(data: Record<string, unknown>): string | null {
  const item = { kind: "event", type: "status_changed", actor: null, data } as ActivityItem;
  return render(<>{describeEvent(item)}</>).container.textContent;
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
