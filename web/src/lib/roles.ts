import type { Role } from "./types";

const RANK: Record<Role, number> = { user: 0, contributor: 1, admin: 2 };

/** True when `role` grants at least what `minimum` grants (admin ⊇ contributor ⊇ user). */
export function atLeast(role: Role, minimum: Role): boolean {
  return RANK[role] >= RANK[minimum];
}

export const ROLE_LABEL: Record<Role, string> = {
  user: "User",
  contributor: "Contributor",
  admin: "Admin",
};

/** Map a dev persona's Entra-style app roles to the portal role (mirrors the API). */
export function roleFromAppRoles(appRoles: string[]): Role {
  if (appRoles.includes("Admin")) return "admin";
  if (appRoles.includes("Contributor")) return "contributor";
  return "user";
}
