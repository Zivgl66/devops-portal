import { describe, expect, it } from "vitest";

import { clockText, formatDuration, liveState } from "./sla";
import type { Clock } from "./types";

const NOW = Date.parse("2026-12-06T12:00:00Z");
const at = (minutes: number) => new Date(NOW + minutes * 60_000).toISOString();

describe("formatDuration", () => {
  it("shows the two largest units", () => {
    expect(formatDuration(45 * 60_000)).toBe("45m");
    expect(formatDuration(130 * 60_000)).toBe("2h 10m");
    expect(formatDuration(2 * 3600_000)).toBe("2h");
    expect(formatDuration((3 * 1440 + 4 * 60 + 5) * 60_000)).toBe("3d 4h");
  });
});

describe("clocks", () => {
  const running: Clock = { state: "ok", due_at: at(30), warn_at: at(20) };

  it("counts down", () => {
    expect(clockText(running, NOW)).toBe("30m left");
    expect(liveState(running, NOW)).toBe("ok");
  });

  it("turns to warning and breach between server refreshes", () => {
    expect(liveState(running, NOW + 25 * 60_000)).toBe("warning");
    expect(liveState(running, NOW + 40 * 60_000)).toBe("breached");
    expect(clockText(running, NOW + 40 * 60_000)).toBe("Overdue 10m");
  });

  it("leaves finished clocks alone", () => {
    expect(liveState({ ...running, state: "met" }, NOW + 999 * 60_000)).toBe("met");
    expect(clockText({ ...running, state: "paused" }, NOW)).toBe("Paused");
  });
});
