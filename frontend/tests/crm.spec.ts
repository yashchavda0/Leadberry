import { expect, test } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { homeFor, type Identity } from "../lib/crm";

test("copy lead opens editable prefilled new lead form", async ({ page }) => {
  const field = (source: "builtin" | "custom", key: string, label: string, fieldType = "text") => ({ source, key, label, field_type: fieldType, options: [], required: false, help_text: "", width: "half", minimum: null, maximum: null, max_length: 1000, visible_when: null });
  const fields = [field("builtin", "name", "Name"), field("builtin", "company", "Company"), field("builtin", "phone", "Phone"), field("builtin", "product", "Product"), field("builtin", "enquiry", "Enquiry", "textarea"), field("builtin", "tags", "Tags"), field("custom", "budget", "Budget", "number")];
  const definition = { fields, sections: [{ id: "lead", label: "Lead details", fields: fields.map(item => `${item.source}:${item.key}`) }] };
  const source = { id: "source-1", name: "Existing buyer", company: "Acme", phone: "1234567890", email: null, city: "London", state: "", address: "", product: "Old product", enquiry: "Existing requirements", tags: ["returning"], custom_fields: { budget: 120 }, team_id: null, form_team_id: null, form_revision: 3, status_id: "new", status: "New", status_color: "#15803d", source_provider: "manual", assignee: "Owner", assigned_membership_id: "member", team_name: null, next_follow_up_at: null, archived_at: null, row_version: 1, received_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z", status_changed_at: "2026-01-01T00:00:00Z", enquiry_count: 1, duplicate_lead_count: 1, pii_redacted: false };
  let submitted: Record<string, unknown> | null = null;
  await page.route("**/api/v1/**", async route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace("/api/v1", "");
    if (path === "/auth/me") return route.fulfill({ json: { organization_id: "org", membership_id: "member", user_id: "user", display_name: "Owner", is_owner: true, permissions: ["leads.view", "leads.create", "leads.pii.view"], data_scope: "all", landing_page: "/leads", access_mode: "full" } });
    if (path === "/organizations/me") return route.fulfill({ json: { id: "org", slug: "qa", name: "QA", timezone: "UTC", status: "active" } });
    if (path === "/leads/source-1") return route.fulfill({ json: source });
    if (path === "/lead-form") return route.fulfill({ json: { revision: 3, definition } });
    if (path === "/leads/options") return route.fulfill({ json: { statuses: [{ id: "new", name: "New", color: "#15803d", is_default: true, required_fields: [] }] } });
    if (path === "/leads" && request.method() === "POST") { submitted = request.postDataJSON(); return route.fulfill({ status: 201, json: { id: "copied-1", created: true } }); }
    return route.fulfill({ json: { data: [], next_cursor: null, total: 0 } });
  });
  await page.goto("http://127.0.0.1:3000/leads/source-1");
  await page.getByRole("link", { name: "Copy lead" }).click();
  await expect(page).toHaveURL(/\/leads\/new\?copy_from=source-1$/);
  await expect(page.getByRole("heading", { name: "Copy lead", exact: true })).toBeVisible();
  await expect(page.getByLabel("Name", { exact: true })).toHaveValue("Existing buyer");
  await expect(page.getByLabel("Product", { exact: true })).toHaveValue("Old product");
  await expect(page.getByLabel("Budget", { exact: true })).toHaveValue("120");
  await page.getByLabel("Product", { exact: true }).fill("New product");
  await page.getByRole("button", { name: "Create lead", exact: true }).click();
  await expect.poll(() => submitted).toMatchObject({ copy_from_lead_id: "source-1", name: "Existing buyer", product: "New product", custom_fields: { budget: 120 } });
  await page.goto("http://127.0.0.1:3000/leads/source-1");
  await page.getByRole("link", { name: "Copy lead" }).click();
  page.once("dialog", dialog => void dialog.accept());
  await page.getByRole("button", { name: "Back to leads" }).click();
  await expect(page).toHaveURL(/\/leads\/source-1$/);
});

test("lead pagination jumps directly and keeps its position while loading", async ({ page }) => {
  const base = { company: "", phone: "", email: null, city: "", state: "", address: "", product: "", enquiry: "", status_id: "new", status: "New", status_color: "#777777", assignee: "Owner", assigned_membership_id: "member", team_id: null, source_provider: "manual", tags: [], custom_fields: {}, next_follow_up_at: null, archived_at: null, row_version: 1, received_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z", status_changed_at: "2026-01-01T00:00:00Z", pii_redacted: false };
  const leads = Array.from({ length: 250 }, (_, index) => ({ ...base, id: `lead-${index + 1}`, name: `Lead ${index + 1}` }));
  const requests: string[] = [];
  let releaseJump: (() => void) | undefined;
  let delayJump = true;
  await page.route("**/api/v1/**", async route => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace("/api/v1", "");
    if (path === "/auth/me") return route.fulfill({ json: { organization_id: "org", membership_id: "member", user_id: "user", display_name: "Owner", is_owner: true, permissions: ["leads.view", "leads.pii.view"], data_scope: "all", landing_page: "/leads", access_mode: "full" } });
    if (path === "/organizations/me") return route.fulfill({ json: { id: "org", slug: "qa", name: "QA", timezone: "UTC", status: "active" } });
    if (path === "/lead-table-preferences") return route.fulfill({ json: { columns: ["name"] } });
    if (path === "/leads/options") return route.fulfill({ json: { statuses: [{ id: "new", name: "New", color: "#777777", type: "new" }], custom_fields: [], sources: [], accounts: [] } });
    if (path === "/lead-form") return route.fulfill({ json: { revision: 1, definition: { fields: [], sections: [{ id: "lead", label: "Lead details", fields: [] }] } } });
    if (path === "/leads") {
      requests.push(url.searchParams.toString());
      const offset = Number(url.searchParams.get("offset") || (url.searchParams.get("after")?.replace("cursor-", "") ?? 0));
      if (offset === 225 && delayJump) { delayJump = false; await new Promise<void>(resolve => { releaseJump = resolve; }); }
      const limit = Number(url.searchParams.get("limit") || 25);
      return route.fulfill({ json: { data: leads.slice(offset, offset + limit), next_cursor: offset + limit < leads.length ? `cursor-${offset + limit}` : null, total: offset ? null : leads.length } });
    }
    const match = path.match(/^\/leads\/lead-(\d+)$/);
    if (match) return route.fulfill({ json: leads[Number(match[1]) - 1] });
    return route.fulfill({ json: { data: [], next_cursor: null, total: 0 } });
  });
  await page.goto("http://127.0.0.1:3000/leads?q=buyer");
  await expect(page.getByRole("link", { name: "Lead 1", exact: true })).toBeVisible();
  const pagination = page.getByRole("navigation", { name: "Pagination" });
  const pagerLayout = await pagination.evaluate(element => {
    const bounds = element.getBoundingClientRect();
    const size = element.querySelector(".pager-page-size")!.getBoundingClientRect();
    const range = element.querySelector(".pager-range")!.getBoundingClientRect();
    const controls = element.querySelector(".pager-controls")!.getBoundingClientRect();
    return { left: size.left, rangeCenter: (range.left + range.right) / 2, center: (bounds.left + bounds.right) / 2, right: controls.right, width: bounds.right };
  });
  expect(pagerLayout.left).toBeLessThan(pagerLayout.rangeCenter);
  expect(Math.abs(pagerLayout.rangeCenter - pagerLayout.center)).toBeLessThan(2);
  expect(pagerLayout.right).toBeGreaterThan(pagerLayout.rangeCenter);
  await expect(pagination.locator(".pager-range")).toHaveText("Records 1–25 of 250");
  const initialPosition = await pagination.evaluate(element => element.getBoundingClientRect().top + window.scrollY);
  const initialRequestCount = requests.length;
  await page.getByLabel("Page number").fill("10");
  await page.getByLabel("Page number").press("Enter");
  await expect.poll(() => Boolean(releaseJump)).toBe(true);
  await expect(page.locator(".leads-table-loading")).toHaveAttribute("aria-busy", "true");
  await expect(page.locator(".leads-table-loading")).toContainText("Lead 1");
  expect(Math.abs(await pagination.evaluate(element => element.getBoundingClientRect().top + window.scrollY) - initialPosition)).toBeLessThan(2);
  releaseJump!();
  await expect(page.getByRole("link", { name: "Lead 226", exact: true })).toBeVisible();
  expect(requests.slice(initialRequestCount).map(request => new URLSearchParams(request).get("offset"))).toEqual(["225"]);
  expect(requests.every(request => new URLSearchParams(request).get("q") === "buyer")).toBeTruthy();
  await page.getByRole("link", { name: "Lead 226", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Lead 226", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Previous lead" }).click();
  await expect(page.getByRole("heading", { name: "Lead 225", exact: true })).toBeVisible();
  await page.getByRole("link", { name: "Back to leads" }).click();
  await expect(page.getByRole("link", { name: "Lead 225", exact: true })).toBeVisible();
  await expect(page.getByLabel("Page number")).toHaveValue("9");
  await pagination.getByRole("button", { name: "Next", exact: true }).click();
  await expect(page.getByRole("link", { name: "Lead 226", exact: true })).toBeVisible();
  await expect(page.getByLabel("Page number")).toHaveValue("10");
  await pagination.getByRole("button", { name: "Previous", exact: true }).click();
  await expect(page.getByRole("link", { name: "Lead 225", exact: true })).toBeVisible();
  await expect(page.getByLabel("Page number")).toHaveValue("9");
  await page.getByLabel("Rows per page").selectOption("50");
  await expect(page.getByRole("link", { name: "Lead 1", exact: true })).toBeVisible();
  await expect(page.getByLabel("Page number")).toHaveValue("1");
  const beforeInvalidJump = requests.length;
  await page.getByLabel("Page number").fill("6");
  await page.getByLabel("Page number").press("Enter");
  expect(requests.length).toBe(beforeInvalidJump);
  await page.setViewportSize({ width: 320, height: 720 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
});

test("repeated leads show selected custom fields from each matching record", async ({ page }) => {
  const field = (key: string, label: string, fieldType = "text") => ({ source: "custom", key, label, field_type: fieldType, options: [], required: false, help_text: "", width: "half", minimum: null, maximum: null, max_length: 1000, visible_when: null });
  const extraFields = Array.from({ length: 12 }, (_, index) => field(`sample_${index + 1}`, `Sample: Existing customer reference detail ${index + 1}`));
  const lead = { id: "lead-1", name: "Buyer", company: "", phone: "1234567890", email: null, city: "", state: "", address: "", product: "", enquiry: "", status_id: "new", status: "New", status_color: "#777777", assignee: null, assigned_membership_id: null, team_id: null, form_team_id: null, form_revision: 1, source_provider: "manual", tags: [], custom_fields: {}, next_follow_up_at: null, archived_at: null, row_version: 1, received_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z", status_changed_at: "2026-01-01T00:00:00Z", pii_redacted: false, duplicate_lead_count: 3 };
  let pii = true;
  let singleRow = false;
  await page.route("**/api/v1/**", async route => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace("/api/v1", "");
    if (path === "/auth/me") return route.fulfill({ json: { organization_id: "org", membership_id: "member", user_id: "user", display_name: "Owner", is_owner: true, permissions: pii ? ["leads.view", "leads.pii.view"] : ["leads.view"], data_scope: "all", landing_page: "/leads", access_mode: "full" } });
    if (path === "/organizations/me") return route.fulfill({ json: { id: "org", slug: "qa", name: "QA", timezone: "UTC", status: "active" } });
    if (path === "/lead-form") {
      const current = !url.searchParams.has("revision");
      const currentFields = [field("budget", "Budget", "number"), ...(current ? [field("approved", "Approved", "boolean"), ...extraFields] : [])];
      return route.fulfill({ json: { revision: current ? 2 : 1, form_team_id: null, definition: { fields: currentFields, sections: [{ id: "lead", label: "Lead details", fields: current ? currentFields.map(item => `${item.source}:${item.key}`) : ["custom:budget"] }] } } });
    }
    if (path === "/leads/lead-1") return route.fulfill({ json: { ...lead, pii_redacted: !pii } });
    if (path === "/leads/lead-1/related") return route.fulfill({ json: { data: [
      { ...lead, id: "lead-2", name: "First", custom_fields: pii ? { budget: 0, approved: false } : {}, phone_match: true, email_match: false, copy_match: false },
      { ...lead, id: "lead-3", name: "Second", custom_fields: pii ? { budget: 500, approved: true } : {}, phone_match: true, email_match: false, copy_match: false },
    ].slice(0, singleRow ? 1 : 2), next_cursor: null } });
    return route.fulfill({ json: { data: [], next_cursor: null, total: 0 } });
  });
  await page.goto("http://127.0.0.1:3000/leads/lead-1?tab=repeated");
  const section = page.getByRole("region", { name: "Possible matching leads" });
  await section.getByText("Columns", { exact: true }).click();
  const fieldOptions = page.locator(".related-column-options > label");
  await expect(fieldOptions).toHaveCount(14);
  await expect(fieldOptions.first()).toHaveCSS("display", "grid");
  const firstFieldOption = await fieldOptions.nth(0).boundingBox();
  const secondFieldOption = await fieldOptions.nth(1).boundingBox();
  expect(secondFieldOption!.y).toBeGreaterThanOrEqual(firstFieldOption!.y + firstFieldOption!.height);
  await page.getByRole("checkbox", { name: "Budget" }).check();
  await page.getByRole("checkbox", { name: "Approved" }).check();
  await section.getByText("Columns", { exact: true }).click();
  await expect(section.getByRole("row").filter({ hasText: "First" }).getByText("0", { exact: true })).toBeVisible();
  await expect(section.getByRole("row").filter({ hasText: "First" }).getByText("No", { exact: true })).toBeVisible();
  await expect(section.getByRole("row").filter({ hasText: "Second" }).getByText("500", { exact: true })).toBeVisible();
  await expect(section.getByRole("row").filter({ hasText: "Second" }).getByText("Yes", { exact: true })).toBeVisible();
  await page.reload();
  await expect(section.getByRole("columnheader", { name: "Budget" })).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
  await section.getByText("Columns", { exact: true }).click();
  const menuBounds = await page.locator(".related-column-picker-content").boundingBox();
  expect(menuBounds!.x).toBeGreaterThanOrEqual(0);
  expect(menuBounds!.x + menuBounds!.width).toBeLessThanOrEqual(390);
  await section.getByText("Columns", { exact: true }).click();
  await page.setViewportSize({ width: 1039, height: 220 });
  await section.getByText("Columns", { exact: true }).click();
  const shortMenu = page.locator(".related-column-picker-content");
  const shortMenuBounds = await shortMenu.boundingBox();
  const triggerBounds = await section.locator(".related-column-picker-trigger").boundingBox();
  const optionsViewport = shortMenu.locator(".related-column-options");
  await optionsViewport.evaluate(element => { element.scrollTop = element.scrollHeight; });
  const lastOption = optionsViewport.getByRole("checkbox", { name: "Sample: Existing customer reference detail 12" });
  const lastOptionBounds = await lastOption.locator("xpath=..").boundingBox();
  const viewportBounds = await optionsViewport.boundingBox();
  expect(await shortMenu.getAttribute("data-side")).toBe("top");
  expect(shortMenuBounds!.y).toBeGreaterThanOrEqual(0);
  expect(shortMenuBounds!.y + shortMenuBounds!.height).toBeLessThanOrEqual(220);
  expect(lastOptionBounds!.y).toBeGreaterThanOrEqual(viewportBounds!.y);
  expect(lastOptionBounds!.y + lastOptionBounds!.height).toBeLessThanOrEqual(viewportBounds!.y + viewportBounds!.height);
  expect(await optionsViewport.evaluate(element => element.scrollTop + element.clientHeight)).toBeGreaterThanOrEqual(await optionsViewport.evaluate(element => element.scrollHeight - 1));
  await section.getByText("Columns", { exact: true }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  singleRow = true;
  await page.reload();
  const singleLeadRow = section.locator(".related-lead");
  await expect(singleLeadRow).toHaveCount(1);
  await expect(section.locator(".related-leads-scroll")).toHaveClass(/has-single-lead/);
  const singleRowLayout = await singleLeadRow.evaluate(element => ({
    columns: getComputedStyle(element).gridTemplateColumns.trim().split(/\s+/).length,
    cells: [...element.querySelectorAll("td")].map(cell => {
      const rect = cell.getBoundingClientRect();
      return rect.left >= 0 && rect.right <= window.innerWidth;
    }),
  }));
  expect(singleRowLayout.columns).toBe(1);
  expect(singleRowLayout.cells.every(Boolean)).toBeTruthy();
  pii = false;
  await page.reload();
  await expect(section.getByText("Columns", { exact: true })).toHaveCount(0);
  await expect(section.getByText("500", { exact: true })).toHaveCount(0);
});

test("lead navigation follows filtered page sorting and protects unsaved edits", async ({ page }) => {
  const base = { company: "", phone: "", email: null, city: "", state: "", address: "", product: "", enquiry: "", status_id: "new", status: "New", status_color: "#777777", assignee: "Owner", assigned_membership_id: "member", team_id: null, source_provider: "manual", tags: [], custom_fields: {}, next_follow_up_at: null, archived_at: null, row_version: 1, received_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z", status_changed_at: "2026-01-01T00:00:00Z", pii_redacted: false };
  const leads = [
    { ...base, id: "lead-bob", name: "Bob" },
    { ...base, id: "lead-claire", name: "Claire" },
    { ...base, id: "lead-zoe", name: "Zoe" },
    { ...base, id: "lead-charlie", name: "Charlie" },
    { ...base, id: "lead-xavier", name: "Xavier" },
  ];
  let revokeClaire = false;
  const listRequests: string[] = [];
  await page.route("**/api/v1/**", async route => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace("/api/v1", "");
    if (path === "/auth/me") return route.fulfill({ json: { organization_id: "org", membership_id: "member", user_id: "user", display_name: "Owner", is_owner: true, permissions: ["leads.view", "leads.edit", "leads.pii.view"], data_scope: "all", landing_page: "/leads", access_mode: "full" } });
    if (path === "/organizations/me") return route.fulfill({ json: { id: "org", slug: "qa", name: "QA", timezone: "UTC", status: "active" } });
    if (path === "/lead-table-preferences") return route.fulfill({ json: { columns: ["name"] } });
    if (path === "/leads/options") return route.fulfill({ json: { statuses: [{ id: "new", name: "New", color: "#777777", type: "new" }], custom_fields: [], sources: [], accounts: [] } });
    if (path === "/lead-form") return route.fulfill({ json: { revision: 1, definition: { fields: [{ source: "custom", key: "budget", label: "Budget", field_type: "number", options: [], required: false, help_text: "", width: "half", minimum: null, maximum: null, max_length: 1000, visible_when: null }], sections: [{ id: "lead", label: "Lead details", fields: [] }, { id: "extra", label: "Extra details", fields: ["custom:budget"] }] } } });
    if (path === "/leads") {
      listRequests.push(url.searchParams.toString());
      const secondPage = url.searchParams.get("after") === "cursor-1";
      const data = secondPage ? [leads[4], leads[3]] : [leads[2], ...(revokeClaire ? [] : [leads[1]]), leads[0]];
      return route.fulfill({ json: { data, next_cursor: secondPage ? null : "cursor-1", total: secondPage ? null : 5 } });
    }
    const match = path.match(/^\/leads\/(lead-[^/]+)$/);
    if (match) return route.fulfill({ json: leads.find(lead => lead.id === match[1]) });
    return route.fulfill({ json: { data: [], next_cursor: null, total: 0 } });
  });
  await page.goto("http://127.0.0.1:3000/leads?q=buyer");
  await page.getByRole("button", { name: "Sort by Name" }).click();
  await page.getByRole("link", { name: "Bob", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Bob", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Previous lead" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Previous lead" })).toHaveText("Previous");
  await expect(page.getByRole("button", { name: "Next lead" })).toHaveText("Next");
  revokeClaire = true;
  await page.getByLabel("Name", { exact: true }).fill("Unsaved name");
  page.once("dialog", dialog => void dialog.dismiss());
  await page.getByRole("button", { name: "Next lead" }).click();
  await expect(page.getByRole("heading", { name: "Bob", exact: true })).toBeVisible();
  page.once("dialog", dialog => void dialog.accept());
  await page.getByRole("button", { name: "Next lead" }).click();
  await expect(page.getByRole("heading", { name: "Zoe", exact: true })).toBeVisible();
  await page.locator("#lead-status-note").fill("Unsaved status note");
  page.once("dialog", dialog => void dialog.dismiss());
  await page.getByRole("button", { name: "Next lead" }).click();
  await expect(page.getByRole("heading", { name: "Zoe", exact: true })).toBeVisible();
  await page.locator("#lead-status-note").clear();
  await page.getByRole("tab", { name: "Timeline" }).click();
  await page.locator(".lead-activity-form input").fill("Unsaved activity");
  page.once("dialog", dialog => void dialog.dismiss());
  await page.getByRole("button", { name: "Next lead" }).click();
  await expect(page.getByRole("heading", { name: "Zoe", exact: true })).toBeVisible();
  await page.locator(".lead-activity-form input").clear();
  await page.getByRole("tab", { name: "Lead Details", exact: true }).click();
  await page.getByRole("tab", { name: "Extra details" }).click();
  await page.getByLabel("Budget", { exact: true }).fill("200");
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByRole("button", { name: "Next lead" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Next lead" })).toHaveText("Next");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
  page.once("dialog", dialog => void dialog.accept());
  await page.getByRole("button", { name: "Next lead" }).click();
  await expect(page.getByRole("heading", { name: "Charlie", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Next lead" }).click();
  await expect(page.getByRole("heading", { name: "Xavier", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Next lead" })).toBeDisabled();
  await page.getByRole("button", { name: "Previous lead" }).click();
  await expect(page.getByRole("heading", { name: "Charlie", exact: true })).toBeVisible();
  await page.getByRole("link", { name: "Back to leads" }).click();
  await expect(page.getByRole("link", { name: "Charlie", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Sort by Name" }).locator("..")).toHaveAttribute("aria-sort", "ascending");
  await page.getByRole("link", { name: "Charlie", exact: true }).click();
  await page.getByRole("button", { name: "Previous lead" }).click();
  await expect(page.getByRole("heading", { name: "Zoe", exact: true })).toBeVisible();
  await page.getByRole("link", { name: "Back to leads" }).click();
  await expect(page.getByRole("button", { name: "Sort by Name" }).locator("..")).toHaveAttribute("aria-sort", "ascending");
  expect(listRequests.every(request => new URLSearchParams(request).get("q") === "buyer")).toBeTruthy();
  await page.goto("http://127.0.0.1:3000/leads/lead-bob");
  await expect(page.getByRole("button", { name: "Next lead" })).toHaveCount(0);
});

test("global scrollbar theme covers pages and nested scroll containers", async ({ page }) => {
  await page.goto("http://127.0.0.1:3000/login");
  await expect(page.getByRole("heading", { name: "Welcome back" })).toBeVisible();
  const result = await page.evaluate(() => {
    const fixture = document.createElement("div");
    document.body.append(fixture);
    const containers = [
      { tag: "div", className: "" },
      { tag: "textarea", className: "" },
      { tag: "div", className: "ui-dialog" },
      { tag: "div", className: "scroll-area-viewport", direction: "both" },
      { tag: "div", className: "scroll-area-viewport", direction: "y" },
    ].map(({ tag, className, direction }) => {
      const element = document.createElement(tag);
      element.className = className;
      if (direction) element.dataset.direction = direction;
      element.style.cssText = "position: static; transform: none; width: 240px; height: 100px; overflow: auto;";
      if (element instanceof HTMLTextAreaElement) {
        element.wrap = "off";
        element.value = `${"Scrollable text ".repeat(20)}\n`.repeat(50);
      } else {
        const content = document.createElement("div");
        content.style.cssText = "width: 800px; height: 800px; flex-shrink: 0;";
        element.append(content);
      }
      fixture.append(element);
      return element;
    });
    const native = containers.slice(0, -1);
    const theme = getComputedStyle(native[native.length - 1]).scrollbarColor;
    const sameTheme = [document.documentElement, document.body, ...native].every(element => {
      const style = getComputedStyle(element);
      return style.scrollbarWidth === "thin" && style.scrollbarColor === theme;
    });
    const scrollable = containers.every(element => {
      element.scrollTop = 40;
      element.scrollLeft = 40;
      return element.scrollTop > 0 && element.scrollLeft > 0;
    });
    const overlayHidesNativeBar = getComputedStyle(containers[containers.length - 1]).scrollbarWidth === "none";
    fixture.remove();
    return { sameTheme, scrollable, overlayHidesNativeBar, theme };
  });
  expect(result.theme).not.toBe("auto");
  expect(result.sameTheme).toBe(true);
  expect(result.scrollable).toBe(true);
  expect(result.overlayHidesNativeBar).toBe(true);
});

test("sidebar hides scrollbars and reveals more options only while navigation overflows", async ({ page }) => {
  await page.route("**/api/v1/**", async route => {
    const path = new URL(route.request().url()).pathname.replace("/api/v1", "");
    if (path === "/auth/me") return route.fulfill({ json: { organization_id: "org", membership_id: "member", user_id: "user", display_name: "Owner", is_owner: true, permissions: ["dashboard.view", "leads.view", "users.view", "marketplace.view", "api_keys.manage", "reports.view", "settings.view"], data_scope: "all", landing_page: "/users", access_mode: "full" } });
    if (path === "/organizations/me") return route.fulfill({ json: { id: "org", slug: "qa", name: "QA", timezone: "UTC", status: "active" } });
    return route.fulfill({ json: { data: [], next_cursor: null, total: 0 } });
  });
  await page.setViewportSize({ width: 1440, height: 420 });
  await page.goto("http://127.0.0.1:3000/users");
  const sidebar = page.locator(".sidebar");
  const navigationFont = await sidebar.getByRole("link", { name: "Organization", exact: true }).evaluate(element => {
    const style = getComputedStyle(element);
    return { weight: style.fontWeight, size: style.fontSize, family: style.fontFamily };
  });
  const setupTrigger = sidebar.getByRole("button", { name: "Workspace setup" });
  await expect(setupTrigger).toHaveCSS("font-weight", navigationFont.weight);
  await expect(setupTrigger).toHaveCSS("font-size", navigationFont.size);
  await expect(setupTrigger).toHaveCSS("font-family", navigationFont.family);
  const viewport = sidebar.locator(".sidebar-scroll");
  const hint = sidebar.getByRole("button", { name: "Show more navigation options" });
  await expect(hint).toBeVisible();
  await expect(viewport).toHaveCSS("scrollbar-width", "none");
  await expect(sidebar.locator(".scroll-track")).toHaveCount(0);
  await hint.click();
  await expect.poll(() => viewport.evaluate(element => element.scrollTop)).toBeGreaterThan(0);
  await sidebar.getByRole("link", { name: "My account", exact: true }).focus();
  await viewport.evaluate(element => { element.scrollTop = element.scrollHeight; });
  await expect(hint).toHaveCount(0);
  await expect(sidebar.getByRole("link", { name: "My account", exact: true })).toBeVisible();

  await page.setViewportSize({ width: 1440, height: 1200 });
  await expect(hint).toHaveCount(0);
  await sidebar.getByRole("button", { name: "Workspace setup" }).click();
  await page.setViewportSize({ width: 1440, height: 420 });
  await viewport.evaluate(element => { element.scrollTop = 0; });
  await expect(hint).toBeVisible();
  await sidebar.getByRole("button", { name: "Collapse sidebar", exact: true }).click();
  await viewport.evaluate(element => { element.scrollTop = 0; });
  await expect(hint).toBeVisible();
  await hint.focus();
  await hint.press("Enter");
  await expect.poll(() => viewport.evaluate(element => element.scrollTop)).toBeGreaterThan(0);

  await page.setViewportSize({ width: 390, height: 844 });
  const nav = sidebar.getByRole("navigation", { name: "Main", exact: true });
  await expect(nav).toHaveCSS("scrollbar-width", "none");
  await expect(hint).toBeVisible();
  await hint.click();
  await expect.poll(() => nav.evaluate(element => element.scrollLeft)).toBeGreaterThan(0);
  await nav.evaluate(element => { element.scrollLeft = element.scrollWidth; });
  await expect(hint).toHaveCount(0);
});

test("leads table scrolls without a second vertical page scrollbar", async ({ page }) => {
  const lead = { name: "Example lead", company: "Example company", email: "lead@example.com", phone: "", city: "", state: "", address: "", product: "", enquiry: "", status_id: "new", status: "New", status_color: "#777777", source_provider: "manual", source_record_id: null, source_account_name: null, assignee: null, assigned_membership_id: null, team_id: null, team_name: null, tags: [], custom_fields: {}, next_follow_up_at: null, archived_at: null, row_version: 1, received_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z", status_changed_at: "2026-01-01T00:00:00Z", pii_redacted: false };
  await page.route("**/api/v1/**", async route => {
    const path = new URL(route.request().url()).pathname.replace("/api/v1", "");
    if (path === "/auth/me") return route.fulfill({ json: { organization_id: "org", membership_id: "member", user_id: "user", display_name: "Owner", is_owner: true, permissions: ["leads.view", "leads.assign", "leads.create", "leads.pii.view"], data_scope: "all", landing_page: "/leads", access_mode: "export_only" } });
    if (path === "/organizations/me") return route.fulfill({ json: { id: "org", slug: "qa", name: "QA", timezone: "UTC", status: "active" } });
    if (path === "/leads/options") return route.fulfill({ json: { statuses: [], custom_fields: [], sources: [], accounts: [] } });
    if (path === "/lead-table-preferences") return route.fulfill({ json: { columns: ["name", "company", "email", "phone", "status", "received_at"] } });
    if (path === "/leads") return route.fulfill({ json: { data: Array.from({ length: 25 }, (_, index) => ({ ...lead, id: `lead-${index}`, name: `Example lead ${index}` })), next_cursor: "next", total: 100 } });
    return route.fulfill({ json: { data: [], next_cursor: null, total: 0 } });
  });
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto("http://127.0.0.1:3000/leads?integration_id=connection&connection=Website");
  await expect(page.locator(".leads-table tbody tr")).toHaveCount(25);
  await page.getByRole("checkbox", { name: "Select Example lead 0", exact: true }).check();
  for (const size of [{ width: 1366, height: 768 }, { width: 1280, height: 600 }, { width: 390, height: 844 }]) {
    await page.setViewportSize(size);
    await expect.poll(() => page.evaluate(() => {
      const main = document.querySelector(".main")!;
      const table = document.querySelector(".leads-table-area .scroll-area-viewport")!;
      const pager = document.querySelector(".leads-workspace .pager")!;
      return {
        pageOverflows: document.documentElement.scrollHeight > document.documentElement.clientHeight + 1,
        mainOverflows: main.scrollHeight > main.clientHeight + 1,
        pagerVisible: pager.getBoundingClientRect().bottom <= window.innerHeight,
        tableVisible: table.clientHeight >= 80,
        tableOverflows: table.scrollHeight > table.clientHeight,
      };
    })).toEqual({ pageOverflows: false, mainOverflows: false, pagerVisible: true, tableVisible: true, tableOverflows: true });
    const table = page.getByRole("region", { name: "Leads table", exact: true });
    await table.evaluate(element => { element.scrollTop = 100; });
    await expect.poll(() => table.evaluate(element => element.scrollTop)).toBeGreaterThan(0);
  }
  await page.goto("http://127.0.0.1:3000/users");
  await expect(page.locator(".layout")).toHaveCSS("overflow", "visible");
});

test("working hours supports day selection, per-day hours and saving on mobile", async ({ page }, testInfo) => {
  let savedDays: Record<string, { start: string; end: string }> | null = null;
  await page.route("**/api/v1/**", async route => {
    const path = new URL(route.request().url()).pathname.replace("/api/v1", "");
    if (path === "/auth/me") return route.fulfill({ json: { organization_id: "org", membership_id: "member", user_id: "user", display_name: "Owner", is_owner: true, permissions: ["settings.view", "settings.manage"], data_scope: "all", landing_page: "/settings/work-schedule", access_mode: "full" } });
    if (path === "/organizations/me") return route.fulfill({ json: { id: "org", slug: "qa", name: "QA", timezone: "Asia/Kolkata", status: "active" } });
    if (path === "/organizations/work-schedule") {
      if (route.request().method() === "PUT") {
        savedDays = route.request().postDataJSON().days;
        return route.fulfill({ json: { days: savedDays, timezone: "Asia/Kolkata", configured: true } });
      }
      return route.fulfill({ json: { days: savedDays || {}, timezone: "Asia/Kolkata", configured: savedDays !== null } });
    }
    return route.fulfill({ json: { data: [], next_cursor: null, total: 0 } });
  });
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("http://127.0.0.1:3000/settings/work-schedule");
  const schedule = page.locator("#work-schedule");
  const preview = page.getByRole("complementary", { name: "Weekly schedule preview" });
  const save = schedule.getByRole("button", { name: "Save working hours" });
  await expect(schedule.getByRole("checkbox")).toHaveCount(7);
  await expect(schedule.getByRole("checkbox", { name: "Monday", exact: true })).toBeChecked();
  await expect(schedule.getByRole("checkbox", { name: "Saturday", exact: true })).not.toBeChecked();
  await expect(preview).toContainText("5 working days");
  await expect(schedule.locator(".work-schedule-timezone")).toHaveText("Asia/Kolkata");
  await schedule.screenshot({ path: testInfo.outputPath("working-hours-desktop.png") });
  await schedule.getByRole("checkbox", { name: "Saturday", exact: true }).check();
  await schedule.getByLabel("Start time", { exact: true }).fill("10:00");
  await schedule.getByLabel("End time", { exact: true }).fill("09:00");
  await expect(schedule.getByRole("alert")).toContainText("End time must be later");
  await expect(save).toBeDisabled();
  await schedule.getByLabel("End time", { exact: true }).fill("18:00");
  await expect(preview).toContainText("10:00 - 18:00");
  await schedule.getByRole("button", { name: "Different hours by day", exact: true }).click();
  await schedule.getByLabel("Saturday end", { exact: true }).fill("14:00");
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await schedule.screenshot({ path: testInfo.outputPath("working-hours-mobile.png") });
  await save.click();
  await expect(schedule.getByText("All changes saved", { exact: true })).toBeVisible();
  expect(savedDays).toEqual({
    monday: { start: "10:00", end: "18:00" }, tuesday: { start: "10:00", end: "18:00" },
    wednesday: { start: "10:00", end: "18:00" }, thursday: { start: "10:00", end: "18:00" },
    friday: { start: "10:00", end: "18:00" }, saturday: { start: "10:00", end: "14:00" },
  });
  await page.reload();
  await expect(schedule.getByLabel("Saturday end", { exact: true })).toHaveValue("14:00");
  await expect(save).toBeDisabled();
  for (const day of ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]) {
    await schedule.getByRole("checkbox", { name: day, exact: true }).uncheck();
  }
  await expect(schedule).toContainText("All sign-ins will be treated as after-hours once saved.");
  await save.click();
  await expect(schedule.getByText("All changes saved", { exact: true })).toBeVisible();
  expect(savedDays).toEqual({});
});

test("working hours preserves read-only access and existing custom hours", async ({ page }) => {
  await page.route("**/api/v1/**", async route => {
    const path = new URL(route.request().url()).pathname.replace("/api/v1", "");
    if (path === "/auth/me") return route.fulfill({ json: { organization_id: "org", membership_id: "member", user_id: "user", display_name: "Viewer", is_owner: false, permissions: ["settings.view"], data_scope: "own", landing_page: "/settings/work-schedule", access_mode: "full" } });
    if (path === "/organizations/me") return route.fulfill({ json: { id: "org", slug: "qa", name: "QA", timezone: "UTC", status: "active" } });
    if (path === "/organizations/work-schedule") return route.fulfill({ json: { days: { monday: { start: "09:00:00", end: "17:00:00" }, friday: { start: "10:00:00", end: "14:00:00" } }, timezone: "UTC", configured: true } });
    return route.fulfill({ json: { data: [], next_cursor: null, total: 0 } });
  });
  await page.goto("http://127.0.0.1:3000/settings/work-schedule");
  const schedule = page.locator("#work-schedule");
  await expect(schedule.getByLabel("Friday end", { exact: true })).toHaveValue("14:00");
  await expect(schedule.getByLabel("Friday end", { exact: true })).toBeDisabled();
  await expect(schedule.getByRole("checkbox", { name: "Monday", exact: true })).toBeDisabled();
  await expect(schedule.getByRole("button", { name: "Every day", exact: true })).toBeDisabled();
  await expect(schedule.getByRole("button", { name: "Save working hours" })).toHaveCount(0);
  await expect(schedule.getByRole("complementary", { name: "Weekly schedule preview" })).toContainText("2 working days");
});

test("repeat indicator stays compact and accessible", async ({ page }) => {
  const lead = { name: "YASH AJAYBHAI CHAVDA", company: "", email: null, phone: "", city: "", state: "", address: "", product: "", enquiry: "", status_id: "new", status: "New", status_color: "#777777", source_provider: "manual", source_record_id: null, source_account_name: null, assignee: null, assigned_membership_id: null, team_id: null, team_name: null, tags: [], custom_fields: {}, next_follow_up_at: null, archived_at: null, row_version: 1, received_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z", status_changed_at: "2026-01-01T00:00:00Z", pii_redacted: false };
  await page.route("**/api/v1/**", async route => {
    const path = new URL(route.request().url()).pathname.replace("/api/v1", "");
    if (path === "/auth/me") return route.fulfill({ json: { organization_id: "org", membership_id: "member", user_id: "user", display_name: "Owner", is_owner: true, permissions: ["leads.view"], data_scope: "all", landing_page: "/leads", access_mode: "full" } });
    if (path === "/organizations/me") return route.fulfill({ json: { id: "org", slug: "qa", name: "QA", timezone: "UTC", status: "active" } });
    if (path === "/leads/options") return route.fulfill({ json: { statuses: [], custom_fields: [], sources: [], accounts: [] } });
    if (path === "/lead-table-preferences") return route.fulfill({ json: { columns: ["name", "company", "email", "phone", "status_changed_at", "status", "source_name", "received_at"] } });
    if (path === "/leads") return route.fulfill({ json: { data: [{ ...lead, id: "regular" }, { ...lead, id: "repeated", duplicate_lead_count: 10 }], next_cursor: null, total: 2 } });
    return route.fulfill({ json: { data: [], next_cursor: null, total: 0 } });
  });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("http://127.0.0.1:3000/leads");
  const rows = page.locator(".leads-table tbody tr");
  await expect(rows).toHaveCount(2);
  const indicator = rows.nth(1).getByRole("img", { name: "Repeated lead: 10" });
  await expect(indicator).toBeVisible();
  expect((await rows.nth(1).boundingBox())!.height).toBe((await rows.nth(0).boundingBox())!.height);
  await indicator.focus();
  await expect(page.getByRole("tooltip", { name: "Repeated lead: 10" })).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(indicator).toBeVisible();
});

test("selected lead assignment shows and pages all teams inside the dialog", async ({ page }, testInfo) => {
  test.setTimeout(60000);
  const teams = Array.from({ length: 101 }, (_, index) => ({ id: `team-${index + 1}`, name: `Team ${index + 1}`, is_active: true }));
  const lead = { id: "lead-1", name: "Example lead", company: "", email: null, phone: "", city: "", state: "", address: "", product: "", enquiry: "", status_id: "new", status: "New", status_color: "#777777", source_provider: "manual", source_record_id: null, source_account_name: null, assignee: null, assigned_membership_id: null, team_id: null, team_name: null, tags: [], custom_fields: {}, next_follow_up_at: null, archived_at: null, row_version: 1, received_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z", status_changed_at: "2026-01-01T00:00:00Z", pii_redacted: false };
  let submitted: unknown;
  await page.route("**/api/v1/**", async route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace("/api/v1", "");
    if (path === "/auth/me") return route.fulfill({ json: { organization_id: "org", membership_id: "member", user_id: "user", display_name: "Owner", is_owner: true, permissions: ["leads.view", "leads.assign"], data_scope: "all", landing_page: "/leads", access_mode: "full" } });
    if (path === "/organizations/me") return route.fulfill({ json: { id: "org", slug: "qa", name: "QA", timezone: "UTC", status: "active" } });
    if (path === "/leads/options") return route.fulfill({ json: { statuses: [], custom_fields: [], sources: [], accounts: [] } });
    if (path === "/lead-table-preferences") return route.fulfill({ json: { columns: ["name"] } });
    if (path === "/leads") return route.fulfill({ json: { data: [lead], next_cursor: null, total: 1 } });
    if (path === "/teams") {
      const search = (url.searchParams.get("q") || "").toLowerCase();
      const matching = teams.filter(team => team.name.toLowerCase().includes(search));
      const start = Number(url.searchParams.get("after") || 0);
      return route.fulfill({ json: { data: matching.slice(start, start + 100), next_cursor: start + 100 < matching.length ? String(start + 100) : null, ...(start === 0 ? { total: matching.length } : {}) } });
    }
    if (path === "/leads/bulk-assignment/selected" && request.method() === "POST") { submitted = request.postDataJSON(); return route.fulfill({ json: { count: 1 } }); }
    if (path === "/leads/bulk-assignment/unassigned") return route.fulfill({ json: { count: 1 } });
    return route.fulfill({ json: { data: [], next_cursor: null, total: 0 } });
  });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("http://127.0.0.1:3000/leads");
  await page.getByRole("checkbox", { name: "Select Example lead" }).check();
  await page.getByRole("button", { name: "Assign selected", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Assign selected leads" });
  const teamInput = dialog.getByRole("combobox", { name: "Team" });
  await teamInput.click();
  await expect(dialog.getByRole("button", { name: "Team 1", exact: true })).toBeVisible();
  await expect(dialog.locator(".lead-assignment-menu")).toHaveCSS("position", "static");
  const desktopBounds = await dialog.evaluate(element => ({ dialog: element.getBoundingClientRect().bottom, menu: element.querySelector(".lead-assignment-menu")!.getBoundingClientRect().bottom }));
  expect(desktopBounds.menu).toBeLessThanOrEqual(desktopBounds.dialog);
  await page.setViewportSize({ width: 680, height: 390 });
  const shortBounds = await dialog.evaluate(element => {
    const dialogRect = element.getBoundingClientRect();
    const listRect = element.querySelector(".scroll-area-viewport")!.getBoundingClientRect();
    const footerRect = element.querySelector(".ui-dialog-footer")!.getBoundingClientRect();
    const teamRect = Array.from(element.querySelectorAll(".lead-assignment-option")).find(option => option.textContent?.trim() === "Team 1")!.getBoundingClientRect();
    return { top: dialogRect.top, bottom: dialogRect.bottom, listTop: listRect.top, listBottom: listRect.bottom, teamTop: teamRect.top, teamBottom: teamRect.bottom, footerBottom: footerRect.bottom };
  });
  expect(shortBounds.teamTop).toBeGreaterThanOrEqual(shortBounds.listTop);
  expect(shortBounds.teamBottom).toBeLessThanOrEqual(shortBounds.listBottom);
  expect(shortBounds.footerBottom).toBeLessThanOrEqual(shortBounds.bottom);
  expect(shortBounds.top).toBeGreaterThanOrEqual(0);
  expect(shortBounds.bottom).toBeLessThanOrEqual(390);
  await dialog.screenshot({ path: testInfo.outputPath("assignment-short.png") });
  await page.setViewportSize({ width: 320, height: 300 });
  await dialog.getByRole("button", { name: "Team 1", exact: true }).click();
  await expect(teamInput).toHaveValue("Team 1");
  await page.setViewportSize({ width: 680, height: 390 });
  await teamInput.click();
  await dialog.getByRole("button", { name: "Next", exact: true }).click();
  await dialog.getByRole("button", { name: "Team 101", exact: true }).click();
  await expect(teamInput).toHaveValue("Team 101");
  await page.setViewportSize({ width: 390, height: 420 });
  await teamInput.click();
  await teamInput.fill("Team 101");
  await expect(dialog.getByRole("button", { name: "Team 101", exact: true })).toBeVisible();
  const mobileBounds = await dialog.evaluate(element => ({ list: element.querySelector(".scroll-area-viewport")!.getBoundingClientRect().bottom, option: Array.from(element.querySelectorAll(".lead-assignment-option")).find(option => option.textContent?.trim() === "Team 101")!.getBoundingClientRect().bottom, footer: element.querySelector(".ui-dialog-footer")!.getBoundingClientRect().bottom, dialog: element.getBoundingClientRect().bottom }));
  expect(mobileBounds.option).toBeLessThanOrEqual(mobileBounds.list);
  expect(mobileBounds.footer).toBeLessThanOrEqual(mobileBounds.dialog);
  await dialog.getByRole("button", { name: "Team 101", exact: true }).click();
  const fit = await dialog.evaluate(element => ({ width: element.clientWidth, scrollWidth: element.scrollWidth }));
  expect(fit.scrollWidth).toBeLessThanOrEqual(fit.width);
  await dialog.getByRole("button", { name: "Review assignment" }).click();
  const confirmation = page.getByRole("alertdialog", { name: "Assign selected leads?" });
  await expect(confirmation).toContainText("Team 101");
  await confirmation.getByRole("button", { name: "Assign leads" }).click();
  await expect.poll(() => submitted).toEqual({ team_id: "team-101", leads: [{ id: "lead-1", row_version: 1 }] });
  await page.getByRole("button", { name: "Assign unassigned", exact: true }).click();
  const unassignedDialog = page.getByRole("dialog", { name: "Assign unassigned leads" });
  await unassignedDialog.getByRole("combobox", { name: "Team", exact: true }).click();
  await expect(unassignedDialog.locator(".lead-assignment-menu")).toHaveCSS("position", "static");
  await unassignedDialog.getByRole("button", { name: "Next", exact: true }).click();
  await expect(unassignedDialog.getByRole("button", { name: "Team 101", exact: true })).toBeVisible();
});

test("lead access distinguishes people and manages access by email", async ({ page }, testInfo) => {
  test.setTimeout(60000);
  const members = [{ id: "member-1", display_name: "Yash Chavda", email: "first@example.com", status: "active" }, { id: "member-2", display_name: "Yash Chavda", email: "second@example.com", status: "active" }];
  const grants = new Set(["member-1"]);
  const lead = { id: "access-test", name: "Access lead", company: "", phone: "", email: null, city: "", state: "", address: "", product: "", enquiry: "", status_id: "new", status: "New", status_color: "#777777", assignee: null, assigned_membership_id: null, team_id: null, team_name: null, source_provider: "manual", source_account_name: null, tags: [], custom_fields: {}, next_follow_up_at: null, archived_at: null, row_version: 1, received_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z", status_changed_at: "2026-01-01T00:00:00Z", pii_redacted: false };
  await page.route("**/api/v1/**", async route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace("/api/v1", "");
    if (path === "/auth/me") return route.fulfill({ json: { organization_id: "org", membership_id: "member", user_id: "user", display_name: "Owner", is_owner: true, permissions: ["leads.view", "leads.edit", "leads.pii.view", "leads.share", "users.manage", "leads.archive"], data_scope: "all", landing_page: "/leads", access_mode: "full" } });
    if (path === "/organizations/me") return route.fulfill({ json: { id: "org", slug: "qa", name: "QA", timezone: "UTC", status: "active" } });
    if (path === "/lead-form") return route.fulfill({ json: { revision: 1, definition: { fields: [], sections: [{ id: "lead", label: "Lead details", fields: [] }] } } });
    if (path === "/leads/options") return route.fulfill({ json: { statuses: [{ id: "new", name: "New", color: "#777777", type: "new" }], custom_fields: [] } });
    if (path === "/leads/shareable-users") {
      const query = (url.searchParams.get("q") || "").toLowerCase();
      return route.fulfill({ json: { data: members.filter(member => `${member.display_name} ${member.email}`.toLowerCase().includes(query)), next_cursor: null } });
    }
    if (path === "/leads/access-test/access/member-2") { if (request.method() === "PUT") grants.add("member-2"); else grants.delete("member-2"); return route.fulfill({ json: {} }); }
    if (path === "/leads/access-test/access") return route.fulfill({ json: { data: members.filter(member => grants.has(member.id)) } });
    if (path === "/leads/access-test") return route.fulfill({ json: lead });
    return route.fulfill({ json: { data: [], next_cursor: null, total: 0 } });
  });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("http://127.0.0.1:3000/leads/access-test");
  const reload = page.getByRole("button", { name: "Reload", exact: true });
  const originalHeight = (await reload.boundingBox())!.height;
  await page.getByRole("button", { name: "Manage lead access" }).click();
  const panel = page.getByRole("dialog", { name: "Manage lead access" });
  const shared = panel.getByRole("region", { name: "Shared with" });
  const available = panel.getByRole("region", { name: "Add people" });
  await expect(shared.getByText("first@example.com")).toBeVisible();
  await expect(available.getByText("second@example.com")).toBeVisible();
  await expect(panel.getByRole("navigation", { name: "Pagination" })).toHaveCount(0);
  expect(Math.abs((await reload.boundingBox())!.height - originalHeight)).toBeLessThan(1);
  await panel.getByLabel("Search users").fill("second@example.com");
  await expect(available.getByText("second@example.com")).toBeVisible();
  await available.getByRole("button", { name: "Grant access to Yash Chavda (second@example.com)" }).click();
  await expect(shared.getByText("second@example.com")).toBeVisible();
  await panel.screenshot({ path: testInfo.outputPath("lead-access-desktop.png") });
  await shared.getByRole("button", { name: "Remove access for Yash Chavda (second@example.com)" }).click();
  await expect(available.getByText("second@example.com")).toBeVisible();
  await panel.getByLabel("Search users").fill("not found");
  await expect(available.getByText("No matching users.")).toBeVisible();
  await page.keyboard.press("Escape");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("button", { name: "Manage lead access" }).click();
  const bounds = (await panel.boundingBox())!;
  expect(bounds.x).toBeGreaterThanOrEqual(0);
  expect(bounds.x + bounds.width).toBeLessThanOrEqual(390);
  await panel.screenshot({ path: testInfo.outputPath("lead-access-mobile.png") });
});

test("large lead form choices use search, badges and scroll without native dropdowns", async ({ page }) => {
  const options = Array.from({ length: 120 }, (_, index) => `Option ${index + 1}`);
  const fields = [
    { source: "builtin", key: "name", label: "Name", field_type: "text", options: [], required: true, help_text: "", width: "full", minimum: null, maximum: null, max_length: 200, visible_when: null },
    { source: "builtin", key: "company", label: "Company", field_type: "text", options: [], required: false, help_text: "", width: "half", minimum: null, maximum: null, max_length: 200, visible_when: null },
    { source: "builtin", key: "phone", label: "Phone", field_type: "phone", options: [], required: false, help_text: "", width: "half", minimum: null, maximum: null, max_length: 40, visible_when: null },
    { source: "builtin", key: "email", label: "Email", field_type: "email", options: [], required: false, help_text: "", width: "half", minimum: null, maximum: null, max_length: 320, visible_when: null },
    { source: "builtin", key: "city", label: "City", field_type: "text", options: [], required: false, help_text: "", width: "half", minimum: null, maximum: null, max_length: 100, visible_when: null },
    { source: "builtin", key: "state", label: "State", field_type: "text", options: [], required: false, help_text: "", width: "half", minimum: null, maximum: null, max_length: 100, visible_when: null },
    { source: "builtin", key: "address", label: "Address", field_type: "textarea", options: [], required: false, help_text: "", width: "half", minimum: null, maximum: null, max_length: 1000, visible_when: null },
    { source: "builtin", key: "product", label: "Product", field_type: "text", options: [], required: false, help_text: "", width: "half", minimum: null, maximum: null, max_length: 200, visible_when: null },
    { source: "builtin", key: "enquiry", label: "Enquiry", field_type: "textarea", options: [], required: false, help_text: "", width: "full", minimum: null, maximum: null, max_length: 10000, visible_when: null },
    { source: "builtin", key: "tags", label: "Tags", field_type: "text", options: [], required: false, help_text: "", width: "half", minimum: null, maximum: null, max_length: 1039, visible_when: null },
    { source: "custom", key: "large_radio", label: "Large radio", field_type: "radio", options, required: false, help_text: "", width: "full", minimum: null, maximum: null, max_length: 1000, visible_when: null },
    { source: "custom", key: "large_check", label: "Large checklist", field_type: "checkboxes", options, required: false, help_text: "", width: "full", minimum: null, maximum: null, max_length: 1000, visible_when: null },
    { source: "custom", key: "large_select", label: "Large dropdown", field_type: "select", options, required: false, help_text: "", width: "full", minimum: null, maximum: null, max_length: 1000, visible_when: null },
    { source: "custom", key: "small_radio", label: "Small radio", field_type: "radio", options: ["Yes", "No"], required: false, help_text: "", width: "full", minimum: null, maximum: null, max_length: 1000, visible_when: null },
    { source: "custom", key: "small_check", label: "Small checklist", field_type: "checkboxes", options: ["Email", "Phone"], required: false, help_text: "", width: "full", minimum: null, maximum: null, max_length: 1000, visible_when: null },
  ];
  const definition = { fields, sections: [{ id: "lead", label: "Lead details", fields: fields.map(field => `${field.source}:${field.key}`) }] };
  await page.route("**/api/v1/**", async route => {
    const path = new URL(route.request().url()).pathname.replace("/api/v1", "");
    if (path === "/auth/me") return route.fulfill({ json: { organization_id: "org", membership_id: "member", user_id: "user", display_name: "Owner", is_owner: true, permissions: ["settings.view", "settings.manage", "leads.view", "leads.edit", "leads.pii.view"], data_scope: "all", landing_page: "/" } });
    if (path === "/organizations/me") return route.fulfill({ json: { id: "org", slug: "qa", name: "QA", timezone: "UTC", status: "active" } });
    if (path === "/lead-form/draft") return route.fulfill({ json: { version: 1, published_revision: 1, definition } });
    return route.fulfill({ json: { data: [] } });
  });
  await page.goto("http://127.0.0.1:3000/settings/lead-fields");
  await page.getByRole("button", { name: "Preview", exact: true }).click();
  await page.getByRole("button", { name: "Large radio", exact: true }).click();
  await page.getByLabel("Search Large radio").fill("Option 120");
  await page.getByRole("radio", { name: "Option 120", exact: true }).focus();
  await page.keyboard.press("Space");
  await expect(page.getByRole("button", { name: "Large radio", exact: true })).toContainText("Option 120");
  await page.getByRole("button", { name: "Large radio", exact: true }).click();
  await expect(page.getByLabel("Search Large radio")).toHaveValue("");
  await expect(page.getByRole("radio", { name: "Option 120", exact: true })).toBeChecked();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Large checklist", exact: true }).click();
  await page.getByLabel("Search Large checklist").fill("Option 120");
  await page.getByRole("checkbox", { name: "Option 120", exact: true }).check();
  await page.getByLabel("Search Large checklist").fill("Option 1");
  await page.getByRole("checkbox", { name: "Option 1", exact: true }).check();
  for (let index = 2; index <= 7; index++) {
    await page.getByLabel("Search Large checklist").fill(`Option ${index}`);
    await page.getByRole("checkbox", { name: `Option ${index}`, exact: true }).check();
  }
  await page.keyboard.press("Escape");
  const checklist = page.locator('[data-field-key="custom:large_check"]');
  await expect(checklist.locator(".choice-selected-badge")).toHaveCount(8);
  await checklist.getByRole("button", { name: "Remove Option 120 from Large checklist" }).click();
  await expect(checklist.locator(".choice-selected-badge")).toHaveCount(7);
  await page.getByRole("button", { name: "Large checklist", exact: true }).click();
  await page.getByLabel("Search Large checklist").fill("Option 120");
  await expect(page.getByRole("checkbox", { name: "Option 120", exact: true })).not.toBeChecked();
  await page.getByLabel("Search Large checklist").fill("does not exist");
  await expect(page.getByText("No matching options.")).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByRole("radiogroup", { name: "Small radio" }).getByRole("radio", { name: "Yes" }).check();
  await page.getByRole("button", { name: "Small checklist", exact: true }).click();
  await page.getByLabel("Search Small checklist").fill("Email");
  await page.getByRole("checkbox", { name: "Email", exact: true }).check();
  await page.keyboard.press("Escape");
  await expect(page.locator('[data-field-key="custom:small_check"] .choice-selected-badge')).toHaveCount(1);
  await page.getByRole("button", { name: "Large dropdown" }).click();
  await expect(page.getByLabel("Search Large dropdown")).toBeVisible();
  await page.getByLabel("Search Large dropdown").fill("Option 120");
  await page.getByRole("button", { name: "Option 120" }).click();
  await expect(page.getByRole("button", { name: "Large dropdown" })).toContainText("Option 120");
  await expect(page.locator("select[aria-label='Large dropdown']")).toHaveCount(0);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("button", { name: "Mobile preview", exact: true }).click();
  await expect(page.getByRole("button", { name: "Large radio", exact: true })).toContainText("Option 120");
  const badgeFit = await checklist.locator(".choice-selected-badges").evaluate(element => ({ width: element.clientWidth, scrollWidth: element.scrollWidth }));
  expect(badgeFit.scrollWidth).toBeLessThanOrEqual(badgeFit.width);
});

test("dashboard handles missing and available response activity", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  let includeActivity = false;
  const today = new Date().toISOString().slice(0, 10);
  await page.route("**/api/v1/**", async route => {
    const path = new URL(route.request().url()).pathname.replace("/api/v1", "");
    if (path === "/auth/me") return route.fulfill({ json: { organization_id: "org", membership_id: "member", user_id: "user", display_name: "Reader", is_owner: false, permissions: ["dashboard.view"], data_scope: "own", landing_page: "/", access_mode: "full", password_change_required: false, email_verification_required: false } });
    if (path === "/organizations/me") return route.fulfill({ json: { id: "org", name: "Dashboard test", timezone: "UTC", status: "active" } });
    if (path === "/dashboard") return route.fulfill({ json: {
      total: 1, today: 1, converted: 0, lost: 0, open: 1, overdue: 0, upcoming: 0, unscheduled: 1, unassigned: 0, repeat_leads: 0, repeat_contacts: 0, timezone: "UTC",
      statuses: [], sources: [], people: [], trend: [], recent: [], stage_activity: [],
      period: { received: 1, converted: 0, lost: 0, previous_received: 0, previous_converted: 0, previous_lost: 0, start: today, end: today, previous_start: today, previous_end: today },
      quality: { no_contact: 0, no_city: 0 }, aging: { days_0_3: 1, days_4_7: 0, days_8_14: 0, days_15_30: 0, days_over_30: 0, unchanged_7_days: 0 },
      update_speed: { updated: 0, average_days: null, median_days: null }, outcomes: { converted_leads: 0, lost_leads: 0, conversion_events: 0, loss_events: 0 },
      ...(includeActivity ? { response_activity: { leads_with_activity: 1, activities: 2, leads_connected: 1, connected_activities: 1, median_first_activity_hours: 1.5, median_first_connected_hours: null } } : {}),
    } });
    return route.fulfill({ json: {} });
  });
  await page.goto("/");
  await expect(page.getByText("Activity metrics are unavailable.")).toBeVisible();
  includeActivity = true;
  await page.getByRole("button", { name: "Refresh dashboard" }).click();
  await expect(page.getByText("Leads with logged activity")).toBeVisible();
  await expect(page.getByText("2 activities logged")).toBeVisible();
  await expect(page.getByText("1.5h", { exact: true })).toBeVisible();
  expect(errors).toEqual([]);
});

test("lead dashboard shows outcomes, repeat enquiries, date filters and responsive charts", async ({ page }, testInfo) => {
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  const organizationId = randomUUID();
  const membershipId = randomUUID();
  const today = new Date().toISOString().slice(0, 10);
  let restricted = false;
  let fail = false;
  await page.route("**/api/v1/**", async route => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace("/api/v1", "");
    let body: unknown = {};
    if (path === "/auth/me") body = { organization_id: organizationId, membership_id: membershipId, user_id: randomUUID(), is_owner: !restricted, permissions: restricted ? ["dashboard.view"] : ["dashboard.view", "leads.view", "leads.create", "reports.view"], data_scope: restricted ? "own" : "all", landing_page: "/" };
    if (path === "/organizations/me") body = { id: organizationId, name: "Dashboard test workspace", timezone: "Asia/Kolkata", slug: "dashboard-test" };
    if (path === "/dashboard") {
      if (fail) return route.fulfill({ status: 500, json: { code: "internal_error" } });
      const empty = url.searchParams.has("start");
      body = { total: empty ? 0 : 100, today: empty ? 0 : 8, converted: empty ? 0 : 25, lost: empty ? 0 : 15, open: empty ? 0 : 60, overdue: empty ? 0 : 10, upcoming: empty ? 0 : 20, unscheduled: empty ? 0 : 30, unassigned: empty ? 0 : 12, repeat_leads: empty ? 0 : 18, repeat_contacts: empty ? 0 : 7, timezone: "Asia/Kolkata", recent: [],
        period: { received: empty ? 0 : 100, converted: empty ? 0 : 25, lost: empty ? 0 : 15, previous_received: empty ? 0 : 80, previous_converted: empty ? 0 : 16, previous_lost: empty ? 0 : 12, start: today, end: today, previous_start: today, previous_end: today },
        quality: { no_contact: empty ? 0 : 14, no_city: empty ? 0 : 22, never_updated: 0 },
        aging: { days_0_3: empty ? 0 : 10, days_4_7: empty ? 0 : 8, days_8_14: empty ? 0 : 12, days_15_30: empty ? 0 : 10, days_over_30: empty ? 0 : 20, unchanged_7_days: empty ? 0 : 17 },
        update_speed: { updated: empty ? 0 : 40, average_days: empty ? null : 2.4, median_days: empty ? null : 1.1 },
        outcomes: { converted_leads: empty ? 0 : 6, lost_leads: empty ? 0 : 4, conversion_events: empty ? 0 : 7, loss_events: empty ? 0 : 5 },
        stage_activity: empty ? [] : [{ name: "Contacted", leads: 22, transitions: 27 }, { name: "Qualified", leads: 12, transitions: 14 }],
        statuses: empty ? [] : [{ id: "won", name: "Converted", category: "won", color: "#09856d", count: 25 }, { id: "lost", name: "Cancelled", category: "lost", color: "#d65064", count: 15 }, { id: "new", name: "New", category: "new", color: "#3586c9", count: 60 }],
        sources: empty ? [] : [{ name: "manual", count: 100, converted: 25, lost: 15 }],
        people: empty ? [] : [{ id: membershipId, name: "Sales agent", total: 100, converted: 25, lost: 15, open: 60, overdue: 10 }],
        trend: Array.from({ length: 30 }, (_, index) => { const day = new Date(`${today}T12:00:00Z`); day.setUTCDate(day.getUTCDate() - 29 + index); return { day: day.toISOString().slice(0, 10), received: empty ? 0 : index % 8 + 1, converted: empty ? 0 : index % 3 }; }),
      };
    }
    await route.fulfill({ json: body });
  });
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Pipeline health" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "What needs attention" })).toBeVisible();
  await expect(page.getByText("Activity metrics are unavailable.")).toBeVisible();
  await expect(page.locator(".dashboard-metrics .ui-stat-value")).toHaveText(["100", "25", "60", "15", "18", "10"]);
  await expect(page.getByRole("img", { name: "25 converted, 15 lost or cancelled, 60 open" })).toContainText("25.0%");
  await expect(page.locator(".chart-column")).toHaveCount(30);
  await page.locator(".chart-column").last().focus();
  await expect(page.getByRole("tooltip")).toContainText("received");
  await page.keyboard.press("Escape");
  await expect(page.locator(".status-distribution").getByRole("link", { name: "Converted", exact: true })).toHaveAttribute("href", "/leads?status_id=won");
  await page.screenshot({ path: testInfo.outputPath("dashboard-desktop.png"), fullPage: true });
  await page.getByRole("button", { name: "Date range", exact: true }).click();
  await expect(page.getByRole("heading", { name: "No leads in this selection" })).toBeVisible();
  await expect(page.locator(".lead-dashboard")).not.toContainText("NaN");
  await page.getByRole("button", { name: "All time", exact: true }).click();
  await expect(page.locator(".dashboard-metrics .ui-stat-value").first()).toHaveText("100");
  for (const width of [390, 768]) {
    await page.setViewportSize({ width, height: 844 });
    await page.screenshot({ path: testInfo.outputPath(`dashboard-${width}.png`), fullPage: true });
    const overflow = await page.evaluate(() => ({ width: window.innerWidth, scroll: document.documentElement.scrollWidth, elements: Array.from(document.querySelectorAll("body *")).filter(element => element.getBoundingClientRect().right > window.innerWidth + 1 && !element.closest(".analytics-table-scroll")).slice(0, 12).map(element => ({ tag: element.tagName, class: element.className, right: element.getBoundingClientRect().right })) }));
    expect(overflow.scroll, JSON.stringify(overflow)).toBeLessThanOrEqual(overflow.width);
  }
  restricted = true;
  await page.reload();
  await expect(page.getByRole("heading", { name: "Your lead performance" })).toBeVisible();
  await expect(page.locator(".lead-dashboard a")).toHaveCount(0);
  fail = true;
  await page.getByRole("button", { name: "Refresh dashboard", exact: true }).click();
  await expect(page.locator(".lead-dashboard [role=alert]")).toBeVisible();
  expect(errors).toEqual([]);
});

test("marketplace provider-specific credentials, multiple accounts and responsive layout", async ({
  page,
}, testInfo) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/onboarding");
  await page
    .getByLabel("Organization slug")
    .fill(`marketplace-${randomUUID()}`);
  await page.getByLabel("Organization name").fill("Marketplace browser test");
  await page.getByLabel("Your full name").fill("Marketplace owner");
  await page
    .getByLabel("Email", { exact: true })
    .fill(`${randomUUID()}@example.com`);
  await page.getByLabel(/^Password/).fill(`test-password-${randomUUID()}`);
  await page
    .getByRole("button", { name: "Create organization", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "Marketplace browser test" }),
  ).toBeVisible();
  await page.goto("/marketplace");
  await expect(
    page.getByRole("heading", { name: "Marketplace", exact: true }),
  ).toBeVisible();
  await expect(page.locator(".marketplace-provider")).toHaveCount(12);
  const india = page.locator(".marketplace-provider").filter({
    has: page.getByRole("heading", { name: "IndiaMART", exact: true }),
  });
  await expect(
    india.getByRole("button", { name: "Add connection" }),
  ).toBeEnabled();
  await expect(
    page
      .locator(".marketplace-provider")
      .filter({ hasText: "Shopify" })
      .getByRole("button", { name: "Unavailable" }),
  ).toBeDisabled();
  await page.screenshot({
    path: testInfo.outputPath("marketplace-desktop.png"),
    fullPage: true,
  });
  for (const name of ["North sales", "South sales"]) {
    await page.getByRole("tab", { name: "Providers", exact: true }).click();
    await india.getByRole("button", { name: "Add connection" }).click();
    await page.getByLabel("Form name", { exact: true }).fill(name);
    await expect(
      page.getByLabel("Registered mobile number", { exact: true }),
    ).toHaveCount(0);
    const secret = `fake-marketplace-key-${randomUUID()}`;
    await page.getByLabel("API key", { exact: true }).fill(secret);
    const responsePromise = page.waitForResponse(
      (response) =>
        response.url().endsWith("/marketplace/accounts") &&
        response.request().method() === "POST",
    );
    await page
      .getByRole("button", { name: "Save account", exact: true })
      .click();
    const response = await responsePromise;
    expect(response.status()).toBe(201);
    expect(await response.text()).not.toContain(secret);
    await expect(
      page.getByRole("heading", { name, exact: true }),
    ).toBeVisible();
  }
  await expect(page.locator(".marketplace-account")).toHaveCount(2);
  await page
    .getByRole("button", { name: "Settings for North sales", exact: true })
    .click();
  await expect(page.getByLabel("API key", { exact: true })).toHaveValue("");
  await expect(page.getByLabel("Form name", { exact: true })).toHaveValue(
    "North sales",
  );
  await expect(
    page.getByLabel("Registered mobile number", { exact: true }),
  ).toHaveCount(0);
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  const north = page.locator(".marketplace-account").filter({
    has: page.getByRole("heading", { name: "North sales", exact: true }),
  });
  await expect(
    north.getByRole("link", { name: "View leads", exact: true }),
  ).toHaveAttribute("href", /integration_id=.+&connection=North\+sales/);
  await expect(
    north.getByRole("button", { name: "Activate", exact: true }),
  ).toHaveCount(0);
  await expect(north).toContainText("Checking");
  await expect(
    north.getByRole("button", { name: "Testing...", exact: true }),
  ).toBeDisabled();
  await expect(north.locator(".mono")).toContainText("••••");
  await north.getByRole("button", { name: "History", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Connection history", exact: true }),
  ).toBeVisible();
  await expect(page.locator(".marketplace-run")).toContainText("queued");
  await page
    .getByRole("button", { name: "Close connection history", exact: true })
    .click();
  await expect(page.locator(".marketplace-account")).toHaveCount(2);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({
    path: testInfo.outputPath("marketplace-accounts-mobile.png"),
    fullPage: true,
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBeTruthy();
  await page.getByRole("tab", { name: "Providers", exact: true }).click();
  const trade = page.locator(".marketplace-provider").filter({
    has: page.getByRole("heading", { name: "TradeIndia", exact: true }),
  });
  await trade.getByRole("button", { name: "Add connection" }).click();
  await expect(page.getByLabel("User ID", { exact: true })).toBeVisible();
  await expect(page.getByLabel("Profile ID", { exact: true })).toBeVisible();
  await expect(page.getByLabel("API key", { exact: true })).toBeVisible();
  await expect(page.getByLabel("CRM key", { exact: true })).toHaveCount(0);
  await page.screenshot({
    path: testInfo.outputPath("marketplace-setup-mobile.png"),
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBeTruthy();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("marketplace sync schedule and history import explain every hold", async ({
  page,
}) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  const accountId = randomUUID();
  const backfillId = randomUUID();
  const now = Date.now();
  const at = (minutes: number) => new Date(now + minutes * 60000).toISOString();
  let interval = 900;
  let scheduleBody: unknown = null;
  const account = () => ({
    id: accountId,
    provider_code: "indiamart",
    name: "North sales",
    status: "active",
    config: {},
    credential_hint: { crm_key: "••••••••1234" },
    credential_version: 1,
    verified_version: 1,
    row_version: 4,
    last_success_at: at(-3),
    last_received_at: at(-60),
    safe_error_code: null,
    sync_interval_seconds: interval,
    last_run_kind: "sync",
    last_run_state: "completed",
    last_run_error: null,
    last_run_at: at(-3),
    created_at: at(-600),
    updated_at: at(-3),
    schedule_status: {
      live: {
        state: "held",
        reason: "provider_cooldown",
        until: at(12),
        next_request_at: at(12),
      },
      history: {
        id: backfillId,
        state: "active",
        range_start: at(-525600),
        range_end: at(-600),
        windows_total: 53,
        windows_done: 2,
        windows_failed: 0,
        windows_pending: 51,
        fetched_count: 9,
        accepted_count: 7,
        created_at: at(-600),
        finished_at: null,
        reason: "history_not_ready",
        until: at(600),
        eta: at(1000),
      },
    },
  });
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.slice("/api/v1".length);
    const fulfill = (body: unknown, status = 200) =>
      route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(body),
      });
    if (path === "/auth/me")
      return fulfill({
        organization_id: randomUUID(),
        membership_id: randomUUID(),
        user_id: randomUUID(),
        is_owner: true,
        permissions: ["marketplace.view", "marketplace.manage"],
        data_scope: "all",
        landing_page: "/marketplace",
      });
    if (path === "/organizations/me")
      return fulfill({
        id: randomUUID(),
        slug: "schedule-ui",
        name: "Schedule UI",
        timezone: "Asia/Kolkata",
        status: "active",
      });
    if (path === "/marketplace/providers")
      return fulfill({
        data: [
          {
            code: "indiamart",
            name: "IndiaMART",
            category: "marketplace",
            method: "CRM key / Pull API",
            setup: true,
            adapter: true,
            multiple_accounts: true,
            documentation_url: null,
            note: "",
            fields: [
              {
                key: "crm_key",
                label: "API key",
                secret: true,
                required: true,
              },
            ],
            allowed_intervals: [300, 600, 900, 1200, 1800, 3600],
            default_interval_seconds: 900,
            history_days: 365,
          },
        ],
        credential_storage_ready: true,
        worker_online: true,
        worker_last_seen_at: at(0),
      });
    if (path === "/marketplace/accounts")
      return fulfill({ data: [account()], next_cursor: null });
    if (path === `/marketplace/accounts/${accountId}/schedule`) {
      scheduleBody = request.postDataJSON();
      interval = 1800;
      return fulfill(account());
    }
    if (
      path ===
      `/marketplace/accounts/${accountId}/backfills/${backfillId}/windows`
    )
      return fulfill({
        data: [
          {
            id: randomUUID(),
            window_start: at(-10680),
            window_end: at(-600),
            state: "completed",
            attempts: 0,
            next_attempt_at: at(-600),
            next_page: 1,
            hold_reason: null,
            safe_error_code: null,
            fetched_count: 9,
            accepted_count: 7,
            updated_at: at(-500),
          },
          {
            id: randomUUID(),
            window_start: at(-20760),
            window_end: at(-10680),
            state: "pending",
            attempts: 0,
            next_attempt_at: at(600),
            next_page: 1,
            hold_reason: "history_not_ready",
            safe_error_code: "provider_history_not_ready",
            fetched_count: 0,
            accepted_count: 0,
            updated_at: at(-400),
          },
        ],
        next_cursor: null,
      });
    return fulfill({ code: "not_found" }, 404);
  });

  await page.goto("/marketplace");
  await page.getByRole("tab", { name: /Connected accounts/ }).click();
  const row = page
    .locator(".account-row")
    .filter({ has: page.getByRole("heading", { name: "North sales" }) });
  await expect(row).toContainText("every 15 min");
  await expect(row.locator('[data-reason="provider_cooldown"]')).toContainText(
    "IndiaMART temporarily blocked this key",
  );
  await expect(row.locator('[data-reason="provider_cooldown"]')).toContainText(
    /in 1[12] min/,
  );
  await expect(row.locator('[data-reason="history_not_ready"]')).toContainText(
    "24 hours after the key was generated",
  );
  await expect(
    row.getByRole("progressbar", { name: "History import progress" }),
  ).toHaveAttribute("aria-valuenow", "4");
  await expect(
    row.getByRole("button", { name: "Import past leads for North sales" }),
  ).toBeDisabled();

  await row.getByRole("button", { name: "Import details" }).click();
  const details = page.getByRole("dialog");
  await expect(details.getByText("Imported", { exact: true })).toBeVisible();
  await expect(
    details.locator('[data-reason="history_not_ready"]'),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Close history import details" })
    .click();

  await row
    .getByRole("button", { name: "Sync schedule for North sales" })
    .click();
  await page.getByLabel("Sync every").selectOption("300");
  await expect(page.getByRole("dialog")).toContainText(
    "history import pauses at this interval",
  );
  await page.getByLabel("Sync every").selectOption("1800");
  await page.getByRole("button", { name: "Save schedule" }).click();
  expect(scheduleBody).toEqual({ sync_interval_seconds: 1800 });
  await expect(
    page.getByText("North sales now syncs every 30 min."),
  ).toBeVisible();
  await expect(row).toContainText("every 30 min");
});

test("landing selection respects permission revocation and role-only management access", () => {
  const identity: Identity = {
    organization_id: "org",
    membership_id: "member",
    user_id: "user",
    is_owner: false,
    data_scope: "own",
    permissions: ["dashboard.view", "leads.view"],
    landing_page: "/leads",
  };
  expect(homeFor(identity)).toBe("/leads");
  expect(homeFor({ ...identity, permissions: ["dashboard.view"] })).toBe("/");
  expect(
    homeFor({ ...identity, permissions: [], landing_page: "/users" }),
  ).toBe("/account");
  expect(
    homeFor({
      ...identity,
      permissions: ["roles.view"],
      landing_page: "/users",
    }),
  ).toBe("/users");
  expect(
    homeFor({ ...identity, landing_page: "https://invalid.example" }),
  ).toBe("/");
});

test("lead table preferences and typed required fields work in the manual lead form", async ({
  page,
}, testInfo) => {
  const memberId = randomUUID();
  const leadId = randomUUID();
  let columns = [
    "name",
    "company",
    "email",
    "phone",
    "status_changed_at",
    "status",
    "source_name",
    "source_record_id",
  ];
  let created: Record<string, unknown> | null = null;
  let exportedQuery = "";
  let archiveBody: unknown = null;
  let statusChange: {
    status_id: string;
    note: string;
    next_follow_up_at?: string | null;
    row_version: number;
  } | null = null;
  const statusChanges: {
    status_id: string;
    note: string;
    next_follow_up_at?: string | null;
    row_version: number;
  }[] = [];
  let currentStatusId = "status-new";
  let currentStatusName = "New";
  let currentFollowUp: string | null = null;
  let rowVersion = 1;
  let statusHistory: {
    id: string;
    from_status: string;
    to_status: string;
    note: string;
    actor_name: string;
    created_at: string;
  }[] = [];
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.slice("/api/v1".length);
    const method = request.method();
    const fulfill = (body: unknown, status = 200) =>
      route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(body),
      });
    if (path === "/auth/me")
      return fulfill({
        organization_id: randomUUID(),
        membership_id: memberId,
        user_id: randomUUID(),
        is_owner: true,
        permissions: [
          "dashboard.view",
          "leads.view",
          "leads.create",
          "leads.edit",
          "leads.assign",
          "leads.archive",
          "leads.restore",
          "leads.export",
          "leads.pii.view",
        ],
        data_scope: "all",
        landing_page: "/leads",
      });
    if (path === "/organizations/me")
      return fulfill({
        id: randomUUID(),
        slug: "lead-ui-test",
        name: "Lead UI test",
        timezone: "Asia/Kolkata",
        status: "active",
      });
    if (path === "/leads/options")
      return fulfill({
        statuses: [
          {
            id: "status-new",
            name: "New",
            color: "#15803d",
            type: "new",
            is_default: true,
            required_fields: ["phone", "budget", "consent", "segment"],
          },
          {
            id: "status-qualified",
            name: "Qualified",
            color: "#7c3aed",
            type: "working",
            required_fields: [],
          },
          {
            id: "status-contacted",
            name: "Contacted",
            color: "#2563eb",
            type: "working",
            required_fields: [],
          },
          {
            id: "status-follow-up",
            name: "Follow-up scheduled",
            color: "#d97706",
            type: "pending",
            required_fields: ["next_follow_up_at"],
          },
        ],
        custom_fields: [
          {
            field_key: "budget",
            label: "Budget",
            field_type: "number",
            options: [],
            position: 0,
            is_active: true,
          },
          {
            field_key: "consent",
            label: "Consent",
            field_type: "boolean",
            options: [],
            position: 1,
            is_active: true,
          },
          {
            field_key: "segment",
            label: "Segment",
            field_type: "select",
            options: ["Retail", "Wholesale"],
            position: 2,
            is_active: true,
          },
        ],
        sources: ["manual"],
        accounts: [],
      });
    if (path === "/leads/assignees")
      return fulfill({
        data: [{ id: memberId, display_name: "Owner" }],
        next_cursor: null,
      });
    if (path === "/teams")
      return fulfill({ data: [], next_cursor: null, total: 0 });
    if (path === "/leads/export") {
      exportedQuery = url.search;
      return route.fulfill({
        contentType:
          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers: {
          "Content-Disposition": "attachment; filename=filtered-leads.xlsx",
        },
        body: Buffer.from("PK-test-download"),
      });
    }
    if (path === `/leads/${leadId}/archive`) {
      archiveBody = request.postDataJSON();
      return fulfill({ id: leadId });
    }
    if (path === `/leads/${leadId}/status-history` && method === "GET")
      return fulfill({ data: statusHistory });
    if (path === `/leads/${leadId}/status` && method === "POST") {
      statusChange = request.postDataJSON();
      statusChanges.push(statusChange);
      const nextStatus =
        statusChange.status_id === "status-qualified"
          ? "Qualified"
          : statusChange.status_id === "status-contacted"
            ? "Contacted"
            : statusChange.status_id === "status-follow-up"
              ? "Follow-up scheduled"
              : "New";
      statusHistory = [
        ...statusHistory,
        {
          id: randomUUID(),
          from_status: currentStatusName,
          to_status: nextStatus,
          note: statusChange.note,
          actor_name: "Owner",
          created_at: new Date().toISOString(),
        },
      ];
      currentStatusId = statusChange.status_id;
      currentStatusName = nextStatus;
      currentFollowUp = statusChange.next_follow_up_at || null;
      rowVersion += 1;
      return fulfill({ id: leadId, row_version: rowVersion });
    }
    if (path === "/lead-table-preferences" && method === "GET")
      return fulfill({ columns });
    if (path === "/lead-table-preferences" && method === "PUT") {
      columns = request.postDataJSON().columns;
      return fulfill({ columns });
    }
    if (path === "/leads" && method === "GET")
      return fulfill({
        data: [
          {
            id: leadId,
            name: "Example lead",
            company: "Example Co",
            phone: "123456",
            email: "buyer@example.com",
            city: "Pune",
            state: "Maharashtra",
            address: "",
            product: "Equipment",
            enquiry: "Quote request",
            source_provider: "manual",
            source_record_id: null,
            status_id: currentStatusId,
            status: currentStatusName,
            status_color: "#15803d",
            integration_id: null,
            source_account_name: null,
            status_changed_at: new Date().toISOString(),
            assigned_membership_id: memberId,
            assignee: "Owner",
            team_id: null,
            tags: [],
            custom_fields: {},
            next_follow_up_at: null,
            archived_at: null,
            row_version: rowVersion,
            received_at: new Date().toISOString(),
            updated_at: new Date().toISOString(),
            pii_redacted: false,
          },
        ],
        next_cursor: url.searchParams.has("after") ? null : "lead-next",
        total: 26,
      });
    if (path === "/leads" && method === "POST") {
      created = request.postDataJSON();
      return fulfill({ id: leadId }, 201);
    }
    if (path === `/leads/${leadId}` && method === "GET")
      return fulfill({
        id: leadId,
        name: "Manual lead",
        company: "Example Co",
        phone: "123456",
        email: "buyer@example.com",
        city: "Pune",
        state: "Maharashtra",
        address: "",
        product: "Equipment",
        enquiry:
          '<p>Quote <strong>request</strong></p><script>window.__leadEnquiryXss = true</script><img src="x" onerror="window.__leadEnquiryXss = true">',
        source_provider: "manual",
        source_record_id: null,
        status_id: currentStatusId,
        status: currentStatusName,
        status_color: "#15803d",
        integration_id: null,
        source_account_name: null,
        status_changed_at: new Date().toISOString(),
        assigned_membership_id: memberId,
        assignee: "Owner",
        team_id: null,
        tags: [],
        custom_fields: { budget: 45.5, consent: false, segment: "Retail" },
        next_follow_up_at: currentFollowUp,
        archived_at: null,
        row_version: rowVersion,
        received_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
        pii_redacted: false,
      });
    return fulfill({ code: "not_found" }, 404);
  });

  await page.goto(`/leads/${leadId}`);
  await expect(
    page.getByRole("heading", { name: "Manual lead", exact: true }),
  ).toBeVisible();
  await page.getByRole("combobox", { name: "New status", exact: true }).click();
  await page
    .getByRole("option", { name: "Follow-up scheduled", exact: true })
    .click();
  await expect(page.getByLabel("Next contact date & time")).toBeVisible();
  await page.getByLabel("Next contact date & time").fill("2026-11-12T10:30");
  const expectedFollowUp = await page
    .locator("#lead-status-followup")
    .evaluate((element: HTMLInputElement) =>
      new Date(element.value).toISOString(),
    );
  const statusNotes = [
    "Customer requested pricing.",
    "No answer; retry this afternoon.",
    "Customer asked for a quote.",
  ];
  await page.locator("#lead-status-note").fill(statusNotes[0]);
  await page
    .getByRole("button", { name: "Update status", exact: true })
    .click();
  await expect(
    page
      .locator(".lead-current-status")
      .getByText("Follow-up scheduled", { exact: true }),
  ).toBeVisible();
  expect(statusChange).toMatchObject({
    status_id: "status-follow-up",
    note: statusNotes[0],
    next_follow_up_at: expectedFollowUp,
    row_version: 1,
  });
  for (const [statusName, note] of [
    ["Contacted", statusNotes[1]],
    ["Qualified", statusNotes[2]],
  ] as const) {
    await page
      .getByRole("combobox", { name: "New status", exact: true })
      .click();
    await page.getByRole("option", { name: statusName, exact: true }).click();
    await page.locator("#lead-status-note").fill(note);
    await page
      .getByRole("button", { name: "Update status", exact: true })
      .click();
    await expect(
      page
        .locator(".lead-current-status")
        .getByText(statusName, { exact: true }),
    ).toBeVisible();
  }
  expect(statusChanges).toHaveLength(3);
  await page.getByRole("tab", { name: "Timeline", exact: true }).click();
  await expect(
    page.getByText("Status changed: New to Follow-up scheduled"),
  ).toBeVisible();
  await expect(
    page.getByText("Status changed: Follow-up scheduled to Contacted"),
  ).toBeVisible();
  await expect(
    page.getByText("Status changed: Contacted to Qualified"),
  ).toBeVisible();
  for (const note of statusNotes)
    await expect(page.getByText(note, { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "Enquiry", exact: true }).click();
  await expect(page.locator(".lead-enquiry-html strong")).toHaveText("request");
  await expect(page.locator(".lead-enquiry-html script")).toHaveCount(0);
  await expect(page.locator(".lead-enquiry-html img")).toHaveCount(0);
  expect(
    await page.evaluate(
      () =>
        (window as Window & { __leadEnquiryXss?: boolean }).__leadEnquiryXss,
    ),
  ).toBeUndefined();
  await page.getByRole("tab", { name: "Timeline", exact: true }).click();
  currentStatusId = "status-new";
  currentStatusName = "New";
  currentFollowUp = null;
  rowVersion = 1;
  statusHistory = [];

  await page.goto("/leads");
  await expect(
    page.getByRole("columnheader", { name: "Audience ID" }),
  ).toBeVisible();
  await expect(
    page.getByRole("columnheader", { name: "Actions" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Archive Example lead" }),
  ).toBeVisible();
  await expect(page.getByLabel("Tag", { exact: true })).not.toBeVisible();
  await page.getByLabel("Search", { exact: true }).fill("Example");
  await page
    .getByRole("combobox", { name: "Status", exact: true })
    .selectOption("status-new");
  await page.getByRole("button", { name: "Assigned to", exact: true }).click();
  await page.getByLabel("Search assigned to").fill("Owner");
  await expect
    .poll(() =>
      page.getByRole("button", { name: "Owner", exact: true }).count(),
    )
    .toBe(1);
  await page.getByRole("button", { name: "Owner", exact: true }).click();
  await page.getByRole("button", { name: "Apply", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Remove Search filter" }),
  ).toBeVisible();
  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "Excel", exact: true }).click();
  const exported = await downloadPromise;
  expect(exported.suggestedFilename()).toBe("leads.xlsx");
  expect(new URLSearchParams(exportedQuery).get("q")).toBe("Example");
  expect(new URLSearchParams(exportedQuery).get("status_id")).toBe(
    "status-new",
  );
  expect(new URLSearchParams(exportedQuery).get("assignee")).toBe(memberId);
  expect(new URLSearchParams(exportedQuery).has("limit")).toBe(false);
  await page.getByRole("button", { name: "Remove Search filter" }).click();
  await expect(page.getByLabel("Search", { exact: true })).toHaveValue("");
  await page.getByRole("button", { name: "Clear all", exact: true }).click();
  await page
    .getByRole("button", { name: "More filters", exact: false })
    .click();
  await page.getByLabel("Received from").click();
  await page
    .getByRole("grid")
    .getByRole("button", { name: "20", exact: true })
    .click();
  await page.getByLabel("Received through").click();
  await expect(
    page.getByRole("grid").getByRole("button", { name: "19", exact: true }),
  ).toBeDisabled();
  await page.keyboard.press("Escape");
  await page
    .getByRole("button", { name: "Apply filters", exact: true })
    .click();
  await page.getByRole("button", { name: "Clear all", exact: true }).click();
  await page.getByRole("button", { name: "Next", exact: true }).click();
  await expect(page.locator(".lead-index").first()).toHaveText("26");
  await page.getByRole("button", { name: "Previous", exact: true }).click();
  await expect(page.locator(".lead-index").first()).toHaveText("1");
  await page.getByRole("button", { name: "Archive Example lead" }).click();
  await expect(page.getByRole("alertdialog")).toBeVisible();
  await page.getByRole("button", { name: "Archive lead", exact: true }).click();
  await expect(page.getByRole("alertdialog")).toHaveCount(0);
  expect(archiveBody).toEqual({ row_version: 1 });
  await page.getByRole("button", { name: "Columns" }).click();
  await page
    .getByRole("menuitemcheckbox", { name: "Tags", exact: true })
    .click();
  await expect(page.getByRole("columnheader", { name: "Tags" })).toBeVisible();
  await page.keyboard.press("Escape");
  await page.reload();
  await expect(page.getByRole("columnheader", { name: "Tags" })).toBeVisible();
  await page.screenshot({
    path: testInfo.outputPath("leads-desktop.png"),
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({
    path: testInfo.outputPath("leads-mobile.png"),
    fullPage: true,
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBeTruthy();

  await page.getByRole("link", { name: "New lead", exact: true }).click();
  await page.getByLabel("Name", { exact: true }).fill("Manual lead");
  await page.getByLabel("Company", { exact: true }).fill("Example Co");
  await page.getByLabel(/^Phone/).fill("123456");
  await page.getByLabel(/^Budget/).fill("45.5");
  await page.getByRole("combobox", { name: "Consent" }).click();
  await page.getByRole("option", { name: "No", exact: true }).click();
  await page.getByRole("combobox", { name: "Segment" }).click();
  await page.getByRole("option", { name: "Retail", exact: true }).click();
  await page
    .getByLabel("Tags", { exact: true })
    .fill("Priority, Retail, Priority");
  await page.screenshot({
    path: testInfo.outputPath("lead-entry-mobile.png"),
    fullPage: true,
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBeTruthy();
  await page
    .getByRole("button", { name: "Create & add another", exact: true })
    .click();
  await expect(page.getByLabel("Name", { exact: true })).toHaveValue("");
  expect(created).toMatchObject({
    name: "Manual lead",
    tags: ["Priority", "Retail"],
  });
  await page.getByLabel("Name", { exact: true }).fill("Manual lead");
  await page.getByLabel(/^Phone/).fill("123456");
  await page.getByLabel(/^Budget/).fill("45.5");
  await page.getByRole("combobox", { name: "Consent" }).click();
  await page.getByRole("option", { name: "No", exact: true }).click();
  await page.getByRole("combobox", { name: "Segment" }).click();
  await page.getByRole("option", { name: "Retail", exact: true }).click();
  await page.getByRole("button", { name: "Create lead", exact: true }).click();
  expect(created).toMatchObject({
    name: "Manual lead",
    assigned_membership_id: memberId,
    custom_fields: { budget: 45.5, consent: false, segment: "Retail" },
  });
  await expect(
    page.getByRole("heading", { name: "Manual lead", exact: true }),
  ).toBeVisible();
  expect(created).toMatchObject({
    assigned_membership_id: memberId,
    custom_fields: { budget: 45.5, consent: false, segment: "Retail" },
  });
});

test("owner onboarding, roles, invitations, leads, restricted member and responsive navigation", async ({
  page,
  browser,
}) => {
  const password = `test-password-${randomUUID()}`;
  const slug = `browser-${randomUUID()}`;
  const memberEmail = `${randomUUID()}@example.com`;
  const consoleErrors: string[] = [];
  page.on("pageerror", (error) => consoleErrors.push(error.message));
  await page.goto("/leads");
  await expect(page).toHaveURL(/\/login$/);
  await page.goto("/onboarding");
  await page.getByLabel("Organization slug").fill(slug);
  await page.getByLabel("Organization name").fill("Browser Test CRM");
  await page.getByLabel("Your full name").fill("Browser Owner");
  await page
    .getByLabel("Email", { exact: true })
    .fill(`${randomUUID()}@example.com`);
  await page.getByLabel(/^Password/).fill(password);
  await page
    .getByRole("button", { name: "Create organization", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "Browser Test CRM" }),
  ).toBeVisible();
  await page
    .getByRole("link", { name: "User management", exact: true })
    .click();
  const managementNavigation = page.getByRole("navigation", {
    name: "User management sections",
  });
  await expect(managementNavigation.getByRole("link")).toHaveCount(4);
  await expect(
    managementNavigation.getByRole("link", { name: "Users", exact: true }),
  ).toHaveAttribute("aria-current", "page");
  await expect(
    managementNavigation.getByRole("link", { name: "Roles", exact: true }),
  ).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
  await page.getByRole("link", { name: "Roles", exact: true }).click();
  await expect(
    managementNavigation.getByRole("link", { name: "Roles", exact: true }),
  ).toHaveAttribute("aria-current", "page");
  await expect(
    managementNavigation.getByRole("link", { name: "Roles", exact: true }),
  ).toHaveCSS("border-bottom-width", "2px");
  await page.getByRole("button", { name: "+ Create role" }).click();
  await page.getByLabel("Role name").fill("Director");
  await page.getByRole("button", { name: "Save role", exact: true }).click();
  await expect(
    page.getByRole("row").filter({ hasText: "Director" }),
  ).toContainText("Parent");
  await page.getByRole("button", { name: "+ Create role" }).click();
  await page.getByLabel("Role name").fill("Restricted agent");
  await page.getByLabel("Director", { exact: true }).check();
  const leadPermissions = page.locator("fieldset").filter({
    has: page.locator(".permission-group-title").filter({ hasText: /^leads$/ }),
  });
  const headingBounds = await leadPermissions.locator("legend").boundingBox();
  const actionBounds = await leadPermissions
    .locator(".permission-group-actions")
    .boundingBox();
  expect(headingBounds).not.toBeNull();
  expect(actionBounds).not.toBeNull();
  expect(
    Math.abs(
      actionBounds!.x +
        actionBounds!.width -
        headingBounds!.x -
        headingBounds!.width,
    ),
  ).toBeLessThanOrEqual(1);
  expect(
    Math.abs(
      actionBounds!.y +
        actionBounds!.height / 2 -
        headingBounds!.y -
        headingBounds!.height / 2,
    ),
  ).toBeLessThanOrEqual(1);
  await expect(
    leadPermissions.getByRole("button", { name: "Select all", exact: true }),
  ).toHaveCSS("min-height", "26px");
  await expect(leadPermissions.getByRole("button")).toHaveCount(1);
  await page.getByLabel("leads.view", { exact: true }).check();
  await expect(leadPermissions.getByRole("button")).toHaveText("Select all");
  await leadPermissions
    .getByRole("button", { name: "Select all", exact: true })
    .click();
  await expect(page.getByLabel("leads.edit", { exact: true })).toBeChecked();
  await expect(leadPermissions.getByRole("button")).toHaveText("Clear");
  await page.getByLabel("leads.edit", { exact: true }).uncheck();
  await expect(leadPermissions.getByRole("button")).toHaveText("Select all");
  await page.getByLabel("leads.edit", { exact: true }).check();
  await leadPermissions
    .getByRole("button", { name: "Clear", exact: true })
    .click();
  await expect(leadPermissions.getByRole("button")).toHaveText("Select all");
  await expect(
    page.getByLabel("leads.edit", { exact: true }),
  ).not.toBeChecked();
  await page.getByLabel("leads.view", { exact: true }).check();
  await page.getByLabel("dashboard.view", { exact: true }).check();
  await page.getByRole("button", { name: "Save role", exact: true }).click();
  await expect(
    page.getByRole("cell", { name: "Restricted agent" }),
  ).toBeVisible();
  const agentRow = page.getByRole("row").filter({
    has: page.getByRole("cell", { name: "Restricted agent", exact: true }),
  });
  await expect(agentRow).toContainText("Child");
  await expect(
    agentRow.getByRole("cell", { name: "2", exact: true }),
  ).toBeVisible();
  await page.getByRole("link", { name: "Permissions", exact: true }).click();
  const editPermissions = page
    .getByRole("button", { name: "Edit permissions" })
    .first();
  await expect(editPermissions).toBeVisible();
  await expect(editPermissions).toHaveCSS("border-top-width", "0px");
  await expect(editPermissions.locator("svg")).toBeVisible();
  await expect(editPermissions).toHaveText("");
  await editPermissions.click();
  await expect(
    page.getByRole("heading", { name: "Edit role", exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  await page.getByRole("link", { name: "Users", exact: true }).click();
  await page.getByRole("button", { name: "+ Invite user" }).click();
  await page
    .getByLabel("Display name", { exact: true })
    .fill("Restricted Member");
  await page.getByLabel("Email", { exact: true }).fill(memberEmail);
  await page.getByLabel("Restricted agent", { exact: true }).check();
  await page.getByLabel("Landing page", { exact: true }).selectOption("/leads");
  await page
    .getByRole("button", { name: "Create invitation", exact: true })
    .click();
  const token = await page.getByLabel("Private invitation token").inputValue();
  expect(token.length).toBeGreaterThan(100);
  await page.getByRole("button", { name: "Done / hide token" }).click();

  const memberContext = await browser.newContext();
  const memberPage = await memberContext.newPage();
  memberPage.on("pageerror", (error) => consoleErrors.push(error.message));
  await memberPage.goto("http://127.0.0.1:3012/accept-invite");
  await memberPage.getByLabel("Invitation token", { exact: true }).fill(token);
  await memberPage.getByLabel(/^Your password/).fill(password);
  await memberPage
    .getByRole("button", { name: "Accept invitation", exact: true })
    .click();
  await expect(memberPage).toHaveURL(/\/leads$/);
  await expect(
    memberPage.getByRole("heading", { name: "Leads", exact: true }),
  ).toBeVisible();

  await page.getByRole("link", { name: "Teams", exact: true }).click();
  await page.getByRole("button", { name: "+ Create team" }).click();
  await page.getByLabel("Team name").fill("Sales team");
  await page.getByLabel("Restricted Member", { exact: true }).check();
  await page.getByRole("button", { name: "Save team", exact: true }).click();
  const teamRow = page.locator(".source-row").filter({ hasText: "Sales team" });
  await expect(teamRow).toBeVisible();
  await teamRow.getByRole("button", { name: "Edit", exact: true }).click();
  await expect(
    page.getByLabel("Restricted Member", { exact: true }),
  ).toBeChecked();
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  await page.getByRole("link", { name: "Users", exact: true }).click();
  await page
    .getByRole("row")
    .filter({ hasText: "Restricted Member" })
    .getByRole("button", { name: "Edit access" })
    .click();
  await expect(page.getByLabel("Login email")).toHaveValue(memberEmail);
  await expect(page.getByLabel("Login email")).toHaveAttribute("readonly", "");
  await expect(page.getByLabel("leads.assign", { exact: true })).toBeVisible();
  const dashboardOverrides = page.locator("fieldset").filter({
    has: page
      .locator(".permission-group-title")
      .filter({ hasText: /^dashboard$/ }),
  });
  await expect(dashboardOverrides.getByRole("button")).toHaveCount(1);
  await dashboardOverrides
    .getByRole("button", { name: "Select all", exact: true })
    .click();
  await expect(page.getByLabel("dashboard.view", { exact: true })).toHaveValue(
    "allow",
  );
  await expect(dashboardOverrides.getByRole("button")).toHaveText("Clear");
  await page.getByLabel("dashboard.view", { exact: true }).selectOption("deny");
  await expect(dashboardOverrides.getByRole("button")).toHaveText("Select all");
  await dashboardOverrides
    .getByRole("button", { name: "Select all", exact: true })
    .click();
  await dashboardOverrides
    .getByRole("button", { name: "Clear", exact: true })
    .click();
  await expect(page.getByLabel("dashboard.view", { exact: true })).toHaveValue(
    "",
  );
  await expect(dashboardOverrides.getByRole("button")).toHaveText("Select all");
  await page
    .getByLabel("Landing page", { exact: true })
    .selectOption("/account");
  await page.getByRole("button", { name: "Save access", exact: true }).click();
  await expect(
    page.getByRole("heading", {
      name: "Access: Restricted Member",
      exact: true,
    }),
  ).toHaveCount(0);
  await page
    .getByRole("row")
    .filter({ hasText: "Restricted Member" })
    .getByRole("button", { name: "Edit access" })
    .click();
  await expect(page.getByLabel("Landing page", { exact: true })).toHaveValue(
    "/account",
  );
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  await memberPage
    .getByRole("link", { name: "My account", exact: true })
    .click();
  await memberPage
    .getByRole("button", { name: "Sign out", exact: true })
    .click();
  await memberPage.getByLabel("Organization slug").fill(slug);
  await memberPage.getByLabel("Email", { exact: true }).fill(memberEmail);
  await memberPage.getByLabel(/^Password/).fill(password);
  await memberPage
    .getByRole("button", { name: "Sign in", exact: true })
    .click();
  await expect(memberPage).toHaveURL(/\/account$/);

  await page.getByRole("link", { name: "Leads", exact: true }).click();
  await page.getByRole("link", { name: "+ New lead" }).click();
  await page.getByLabel("Name", { exact: true }).fill("Browser pump enquiry");
  await page
    .getByLabel("Company", { exact: true })
    .fill("Browser Manufacturing");
  await page.getByLabel("Phone", { exact: true }).fill("+919998887777");
  await page
    .getByLabel("Email", { exact: true })
    .fill("private-buyer@example.com");
  await page.getByLabel(/^Tags/).fill("urgent, browser");
  await page
    .getByLabel("Enquiry", { exact: true })
    .fill(
      '<p>Private quotation <strong>details</strong></p><script>window.__leadEnquiryXss = true</script><img src="x" onerror="window.__leadEnquiryXss = true">',
    );
  await page.getByLabel("Restricted Member", { exact: true }).check();
  await page.getByRole("button", { name: "Create lead", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Browser pump enquiry" }),
  ).toBeVisible();
  const leadUrl = page.url();
  const statusNotes = [
    "Retry contact on Thursday morning.",
    "Called, no answer; try again later.",
    "Buyer requested a formal quote.",
  ];
  async function changeStatus(
    name: string,
    note: string,
    nextContact?: string,
  ) {
    await expect(
      page.getByRole("combobox", { name: "New status", exact: true }),
    ).toBeVisible();
    await page
      .getByRole("combobox", { name: "New status", exact: true })
      .click();
    await page.getByRole("option", { name, exact: true }).click();
    if (nextContact) {
      await expect(page.locator("#lead-status-followup")).toBeVisible();
      await page.locator("#lead-status-followup").fill(nextContact);
    }
    await page.locator("#lead-status-note").fill(note);
    await page
      .getByRole("button", { name: "Update status", exact: true })
      .click();
    await expect(
      page.locator(".lead-current-status").getByText(name, { exact: true }),
    ).toBeVisible();
  }
  await changeStatus("Pending", statusNotes[0], "2026-11-12T10:30");
  await changeStatus("Contacted", statusNotes[1]);
  await changeStatus("Qualified", statusNotes[2]);
  await page.getByRole("tab", { name: "Timeline", exact: true }).click();
  await expect(page.getByText("Status changed: New to Pending")).toBeVisible();
  await expect(
    page.getByText("Status changed: Pending to Contacted"),
  ).toBeVisible();
  await expect(
    page.getByText("Status changed: Contacted to Qualified"),
  ).toBeVisible();
  for (const note of statusNotes)
    await expect(page.getByText(note, { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "Enquiry", exact: true }).click();
  await expect(page.locator(".lead-enquiry-html strong")).toHaveText("details");
  await expect(page.locator(".lead-enquiry-html script")).toHaveCount(0);
  await expect(page.locator(".lead-enquiry-html img")).toHaveCount(0);
  expect(
    await page.evaluate(
      () =>
        (window as Window & { __leadEnquiryXss?: boolean }).__leadEnquiryXss,
    ),
  ).toBeUndefined();
  await page.getByRole("tab", { name: "Lead Details", exact: true }).click();
  await page.getByRole("button", { name: "Edit lead", exact: true }).click();
  await page.getByLabel("Name", { exact: true }).fill("Updated browser lead");
  await page.getByRole("button", { name: "Save changes", exact: true }).click();
  await expect(
    page.getByRole("link", { name: "Updated browser lead" }),
  ).toBeVisible();
  await page.getByLabel("Search", { exact: true }).fill("Updated");
  await page
    .getByRole("button", { name: "Apply filters", exact: true })
    .click();
  await expect(
    page.getByRole("link", { name: "Updated browser lead" }),
  ).toBeVisible();

  await memberPage.goto(leadUrl);
  await expect(
    memberPage.getByRole("heading", { name: "Updated browser lead" }),
  ).toBeVisible();
  await expect(
    memberPage.getByText("private-buyer@example.com", { exact: true }),
  ).toHaveCount(0);
  await memberPage.getByRole("tab", { name: "Timeline", exact: true }).click();
  await expect(
    memberPage.getByText("Note restricted by contact permission.", {
      exact: true,
    }),
  ).toHaveCount(3);
  for (const note of statusNotes)
    await expect(memberPage.getByText(note, { exact: true })).toHaveCount(0);
  await expect(
    memberPage.getByRole("button", { name: "Edit lead", exact: true }),
  ).toHaveCount(0);
  await expect(
    memberPage.getByRole("button", { name: "Update status", exact: true }),
  ).toHaveCount(0);
  await memberPage.goto("http://127.0.0.1:3012/roles");
  await expect(
    memberPage.getByRole("heading", { name: "Access restricted" }),
  ).toBeVisible();
  await page.goto(leadUrl);
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Archive", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Restore", exact: true }),
  ).toBeVisible();
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Restore", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Archive", exact: true }),
  ).toBeVisible();
  await page
    .getByRole("link", { name: "User management", exact: true })
    .click();
  const memberRow = page.getByRole("row").filter({ hasText: memberEmail });
  await expect(memberRow).toContainText(memberEmail);
  await memberRow.getByRole("button", { name: "Edit access" }).click();
  await page.getByLabel("Display name", { exact: true }).fill("Updated Member");
  await page.getByRole("button", { name: "Save access" }).click();
  await expect(
    page.getByRole("heading", { name: "Access: Restricted Member" }),
  ).toHaveCount(0);
  await expect(memberRow).toContainText("Updated Member");
  await memberRow.getByRole("button", { name: "Delete", exact: true }).click();
  await page
    .getByRole("button", { name: "Confirm delete", exact: true })
    .click();
  await expect(memberRow).toContainText("disabled");
  await expect(memberRow).toContainText("1 roles");
  await memberPage.goto(leadUrl);
  await expect(memberPage).toHaveURL(/\/login$/);
  await page.goto(leadUrl);
  await expect(
    page.getByRole("heading", { name: "Updated browser lead" }),
  ).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("link", { name: "My account", exact: true }).click();
  await expect(page.getByRole("heading", { name: "My account" })).toBeVisible();
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await expect(page).toHaveURL(/\/login$/);
  await memberContext.close();
  expect(consoleErrors).toEqual([]);
});

test("mobile login is usable and invalid credentials are explained", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/login");
  await expect(
    page.getByRole("heading", { name: "Welcome back" }),
  ).toBeVisible();
  await page.getByLabel("Organization slug").fill("missing-organization");
  await page.getByLabel("Email", { exact: true }).fill("missing@example.com");
  await page.getByLabel(/^Password/).fill("incorrect-password-123");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(
    page.getByRole("alert").filter({ hasText: "incorrect" }),
  ).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  expect(await page.evaluate(() => localStorage.length)).toBe(0);
});
