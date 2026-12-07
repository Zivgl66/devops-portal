import { describe, expect, it } from "vitest";

import {
  activeFilterCount,
  bucketLabel,
  csvFileName,
  durationText,
  filtersFromParams,
  hoursOf,
  isPartialBucket,
  percentText,
  presetOf,
  rangeFor,
  toParams,
} from "./dashboard";

const TODAY = new Date("2026-12-07T09:30:00Z");

describe("date ranges", () => {
  it("counts today as the last day", () => {
    expect(rangeFor(7, TODAY)).toEqual({ from: "2026-12-01", to: "2026-12-07" });
    expect(rangeFor(30, TODAY)).toEqual({ from: "2026-11-08", to: "2026-12-07" });
  });

  it("recognises presets and custom ranges", () => {
    expect(presetOf(rangeFor(90, TODAY), TODAY)).toBe("90");
    expect(presetOf({ from: "2026-11-01", to: "2026-11-30" }, TODAY)).toBe("custom");
  });
});

describe("URL filters", () => {
  it("defaults to the last 30 days with no filters", () => {
    const f = filtersFromParams(new URLSearchParams(), TODAY);
    expect(f).toEqual({
      from: "2026-11-08",
      to: "2026-12-07",
      type: "",
      team: "",
      service: "",
      priority: "",
      assignee: "",
    });
    expect(activeFilterCount(f)).toBe(0);
  });

  it("reads filters and ignores a broken range", () => {
    const f = filtersFromParams(
      new URLSearchParams("from=2026-12-05&to=2026-12-01&priority=P1&assignee=none"),
      TODAY,
    );
    expect([f.from, f.to]).toEqual(["2026-11-08", "2026-12-07"]);
    expect(f.priority).toBe("P1");
    expect(activeFilterCount(f)).toBe(2);
  });

  it("round-trips through the query string, leaving out empty filters", () => {
    const f = filtersFromParams(new URLSearchParams("from=2026-11-01&to=2026-11-07&type=bug"), TODAY);
    expect(toParams(f).toString()).toBe("from=2026-11-01&to=2026-11-07&type=bug");
    expect(filtersFromParams(toParams(f), TODAY)).toEqual(f);
  });
});

describe("formatting", () => {
  it("formats durations given in seconds", () => {
    expect(durationText(null)).toBe("—");
    expect(durationText(12)).toBe("<1m");
    expect(durationText(600)).toBe("10m");
    expect(durationText(7200 + 600)).toBe("2h 10m");
    expect(durationText(3 * 86400 + 4 * 3600)).toBe("3d 4h");
  });

  it("formats rates", () => {
    expect(percentText(null)).toBe("—");
    expect(percentText(1)).toBe("100%");
    expect(percentText(0.6667)).toBe("66.7%");
    expect(percentText(0.25)).toBe("25%");
  });

  it("formats hours, bucket labels and file names", () => {
    expect(hoursOf(5400)).toBe(1.5);
    expect(bucketLabel("2026-11-02")).toBe("Nov 2");
    expect(csvFileName("sla", { from: "2026-11-01", to: "2026-11-07" })).toBe(
      "dashboard-sla-2026-11-01-to-2026-11-07.csv",
    );
  });
});

describe("partial buckets", () => {
  const range = { from: "2026-11-04", to: "2026-11-30" };
  const later = new Date("2026-12-20T00:00:00Z");

  it("flags weeks cut by the range", () => {
    expect(isPartialBucket("2026-11-02", "week", range, later)).toBe(true); // starts before
    expect(isPartialBucket("2026-11-09", "week", range, later)).toBe(false);
    expect(isPartialBucket("2026-11-30", "week", range, later)).toBe(true); // runs past the end
  });

  it("flags the bucket that is still running", () => {
    expect(isPartialBucket("2026-12-07", "day", rangeFor(7, TODAY), TODAY)).toBe(true);
    expect(isPartialBucket("2026-12-06", "day", rangeFor(7, TODAY), TODAY)).toBe(false);
  });
});
