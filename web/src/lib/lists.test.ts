import { describe, expect, it } from "vitest";

import { matches, pageCount, rangeText, summaryText } from "./lists";
import { resolveTheme } from "./theme";

describe("list text", () => {
  it("describes the page", () => {
    expect(rangeText(1, 25, 3)).toBe("Showing 1–3 of 3");
    expect(rangeText(2, 25, 60)).toBe("Showing 26–50 of 60");
    expect(rangeText(3, 25, 60)).toBe("Showing 51–60 of 60");
    expect(rangeText(1, 25, 0)).toBe("Showing 0 of 0");
    expect(summaryText(3, 3)).toBe("3 of 3 items");
    expect(summaryText(25, 132, "tickets")).toBe("25 of 132 tickets");
  });

  it("counts pages", () => {
    expect(pageCount(0, 25)).toBe(1);
    expect(pageCount(25, 25)).toBe(1);
    expect(pageCount(26, 25)).toBe(2);
  });

  it("matches any field, case-insensitively", () => {
    expect(matches("", "anything")).toBe(true);
    expect(matches("ci-run", "ci-runners", null)).toBe(true);
    expect(matches("PAYMENTS", undefined, "Payments team")).toBe(true);
    expect(matches("kafka", "ci-runners", "Platform")).toBe(false);
  });
});

describe("theme", () => {
  it("defaults to dark and follows the device only when asked", () => {
    expect(resolveTheme("dark", false)).toBe("dark");
    expect(resolveTheme("light", true)).toBe("light");
    expect(resolveTheme("system", true)).toBe("dark");
    expect(resolveTheme("system", false)).toBe("light");
  });
});
