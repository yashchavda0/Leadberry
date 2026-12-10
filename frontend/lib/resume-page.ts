import type { Identity } from "./crm";

const PREFIX = "crm-resume-page:";
const MAX_AGE = 30 * 24 * 60 * 60 * 1000;
const USER_TABS: Record<string, string> = {
  users: "users.view", activity: "audit.view", roles: "roles.view", permissions: "roles.view",
};

function storageKey(identity: Identity) {
  return `${PREFIX}${identity.organization_id}:${identity.user_id}:${identity.membership_id}`;
}

export function safeResumePath(identity: Identity, raw: string): string | null {
  if (!raw.startsWith("/") || raw.startsWith("//") || raw.includes("\\") || raw.length > 2048) return null;
  let url: URL;
  try { url = new URL(raw, "https://resume.invalid"); } catch { return null; }
  if (url.origin !== "https://resume.invalid" || url.hash) return null;
  const path = url.pathname;
  const can = (permission: string) => identity.permissions.includes(permission);
  let allowed = false;
  if (path === "/") allowed = can("dashboard.view");
  else if (path === "/account") allowed = true;
  else if (path === "/leads/new") allowed = can("leads.view") && can("leads.create");
  else if (path === "/leads" || /^\/leads\/[a-zA-Z0-9_-]+$/.test(path) || path === "/follow-ups") allowed = can("leads.view");
  else if (path === "/users") {
    const tab = url.searchParams.get("tab");
    allowed = tab === "teams" ? identity.is_owner && can("users.manage") : tab ? Boolean(USER_TABS[tab] && can(USER_TABS[tab])) : ["users.view", "roles.view", "audit.view"].some(can) || identity.is_owner && can("users.manage");
  } else if (path === "/roles") allowed = can("roles.view");
  else if (["/settings", "/settings/lead-fields", "/settings/lead-statuses"].includes(path)) allowed = can("settings.view");
  else if (path === "/marketplace") allowed = can("marketplace.view");
  else if (path === "/reports") allowed = can("reports.view");
  else if (path === "/intake") allowed = can("api_keys.manage") || can("assignment_rules.manage");
  if (!allowed) return null;
  const tab = path === "/users" ? url.searchParams.get("tab") : null;
  return tab ? `${path}?tab=${encodeURIComponent(tab)}` : path;
}

export function rememberPage(identity: Identity, path: string): void {
  const safe = safeResumePath(identity, path);
  if (!safe) return;
  try { localStorage.setItem(storageKey(identity), JSON.stringify({ path: safe, savedAt: Date.now() })); } catch { /* Storage can be unavailable. */ }
}

export function rememberedPage(identity: Identity): string | null {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(storageKey(identity)) || "null");
    if (!value || typeof value !== "object" || !("path" in value) || typeof value.path !== "string" || !("savedAt" in value) || typeof value.savedAt !== "number" || !Number.isFinite(value.savedAt) || value.savedAt > Date.now() || Date.now() - value.savedAt > MAX_AGE) return null;
    return safeResumePath(identity, value.path);
  } catch { return null; }
}

export function clearRememberedPage(identity: Identity): void {
  try { localStorage.removeItem(storageKey(identity)); } catch { /* Storage can be unavailable. */ }
}