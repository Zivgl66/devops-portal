import { describe, expect, it } from "vitest";

import { initials } from "../components/ui";
import { timeAgo } from "./tickets";
import { atLeast, roleFromAppRoles } from "./roles";

describe("atLeast", () => {
  it("orders admin > contributor > user", () => {
    expect(atLeast("admin", "contributor")).toBe(true);
    expect(atLeast("admin", "admin")).toBe(true);
    expect(atLeast("contributor", "user")).toBe(true);
    expect(atLeast("contributor", "admin")).toBe(false);
    expect(atLeast("user", "contributor")).toBe(false);
  });
});

describe("roleFromAppRoles", () => {
  it("picks the highest role, defaulting to user", () => {
    expect(roleFromAppRoles(["Contributor", "Admin"])).toBe("admin");
    expect(roleFromAppRoles(["Contributor"])).toBe("contributor");
    expect(roleFromAppRoles([])).toBe("user");
  });
});

describe("initials", () => {
  it("uses first and last name", () => {
    expect(initials("Ada Admin")).toBe("AA");
    expect(initials("Mary Jane Watson")).toBe("MW");
    expect(initials("cole")).toBe("CO");
  });
});

describe("timeAgo", () => {
  const now = Date.parse("2026-12-06T12:00:00Z");
  it("formats relative times", () => {
    expect(timeAgo("2026-12-06T11:59:50Z", now)).toBe("just now");
    expect(timeAgo("2026-12-06T11:55:00Z", now)).toBe("5 minutes ago");
    expect(timeAgo("2026-12-05T12:00:00Z", now)).toBe("yesterday");
  });
});
