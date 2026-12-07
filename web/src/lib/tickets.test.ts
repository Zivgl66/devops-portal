import { describe, expect, it } from "vitest";

import { slug } from "../pages/admin/TicketTypeEditor";
import { displayValue, formatBytes, isVisible } from "./tickets";
import type { FieldDef } from "./types";

const needs: FieldDef = {
  key: "needs",
  label: "Needs",
  type: "multiselect",
  options: [
    { value: "db", label: "Database" },
    { value: "dns", label: "DNS" },
  ],
};
const engine: FieldDef = {
  key: "engine",
  label: "Engine",
  type: "select",
  options: [{ value: "pg", label: "PostgreSQL" }],
  show_if: { field: "needs", equals: "db" },
};

describe("isVisible", () => {
  it("shows unconditional fields", () => {
    expect(isVisible(needs, {})).toBe(true);
  });
  it("follows multiselect 'includes'", () => {
    expect(isVisible(engine, { needs: ["dns"] })).toBe(false);
    expect(isVisible(engine, { needs: ["dns", "db"] })).toBe(true);
  });
  it("follows select and checkbox equality", () => {
    const f: FieldDef = { key: "x", label: "X", type: "text", show_if: { field: "c", equals: true } };
    expect(isVisible(f, { c: true })).toBe(true);
    expect(isVisible(f, { c: false })).toBe(false);
  });
});

describe("displayValue", () => {
  it("uses option labels", () => {
    expect(displayValue(needs, ["db", "dns"])).toBe("Database, DNS");
    expect(displayValue(engine, "pg")).toBe("PostgreSQL");
  });
  it("formats checkboxes and blanks", () => {
    expect(displayValue({ key: "c", label: "C", type: "checkbox" }, false)).toBe("No");
    expect(displayValue(engine, "")).toBe("");
  });
});

describe("slug", () => {
  it("makes valid field keys", () => {
    expect(slug("What do you need?")).toBe("what_do_you_need");
    expect(slug("2FA enabled")).toBe("f_2fa_enabled");
    expect(slug("Production", "-")).toBe("production");
  });
});

describe("formatBytes", () => {
  it("picks a unit", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(2048)).toBe("2 KB");
    expect(formatBytes(3.5 * 1024 * 1024)).toBe("3.5 MB");
  });
});
