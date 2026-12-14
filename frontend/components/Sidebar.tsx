"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import Icon, { type IconName } from "./Icon";
import { useSession } from "./Session";
import { Tip } from "./ui/tip";

export const NAV: { href: string; label: string; permission: string; icon: IconName }[] = [
  { href: "/", label: "Overview", permission: "dashboard.view", icon: "overview" },
  { href: "/leads", label: "Leads", permission: "leads.view", icon: "contacts" },
  { href: "/follow-ups", label: "Follow-ups", permission: "leads.view", icon: "followUps" },
  { href: "/reports", label: "Reports", permission: "reports.view", icon: "reports" },
  { href: "/users", label: "User management", permission: "users.view", icon: "leads" },
  { href: "/marketplace", label: "Marketplace", permission: "marketplace.view", icon: "marketplace" },
  { href: "/intake", label: "Lead intake", permission: "api_keys.manage", icon: "intake" },
  { href: "/settings", label: "Organization", permission: "settings.view", icon: "organization" },
  { href: "/settings/lead-statuses", label: "Lead statuses", permission: "settings.view", icon: "statuses" },
  { href: "/settings/lead-fields", label: "Custom fields", permission: "settings.view", icon: "customFields" },
  { href: "/settings/work-schedule", label: "Working hours", permission: "settings.view", icon: "calendar" },
];
const WORKSPACE_SETUP_PATHS = new Set([
  "/settings/lead-statuses",
  "/settings/lead-fields",
  "/settings/work-schedule",
]);
const STORAGE_KEY = "crm.sidebar-collapsed";

export default function Sidebar() {
  const pathname = usePathname();
  const { can, identity } = useSession();
  const [collapsed, setCollapsed] = useState(false);
  const [setupOpen, setSetupOpen] = useState(() => WORKSPACE_SETUP_PATHS.has(pathname));
  const scrollRef = useRef<HTMLDivElement>(null);
  const navRef = useRef<HTMLElement>(null);
  const [moreOptions, setMoreOptions] = useState(false);
  const scrollContainer = useCallback(() => window.matchMedia("(max-width: 700px)").matches ? navRef.current : scrollRef.current, []);
  const measureOverflow = useCallback(() => {
    const element = scrollContainer();
    if (!element) return;
    const horizontal = element === navRef.current;
    setMoreOptions(horizontal
      ? element.scrollWidth - element.clientWidth - element.scrollLeft > 2
      : element.scrollHeight - element.clientHeight - element.scrollTop > 2);
  }, [scrollContainer]);
  useEffect(() => { try { setCollapsed(localStorage.getItem(STORAGE_KEY) === "1"); } catch { /* preference unavailable */ } }, []);
  useEffect(() => { if (WORKSPACE_SETUP_PATHS.has(pathname)) setSetupOpen(true); }, [pathname]);
  useEffect(() => {
    measureOverflow();
    const observer = new ResizeObserver(measureOverflow);
    if (scrollRef.current) observer.observe(scrollRef.current);
    if (navRef.current) observer.observe(navRef.current);
    window.addEventListener("resize", measureOverflow);
    return () => { observer.disconnect(); window.removeEventListener("resize", measureOverflow); };
  }, [measureOverflow, setupOpen, collapsed, identity]);
  function showMoreOptions() {
    const element = scrollContainer();
    if (!element) return;
    const horizontal = element === navRef.current;
    element.scrollBy({
      [horizontal ? "left" : "top"]: (horizontal ? element.clientWidth : element.clientHeight) * 0.8,
      behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth",
    });
  }
  function toggle() {
    setCollapsed(value => { try { localStorage.setItem(STORAGE_KEY, value ? "0" : "1"); } catch { /* ignore */ } return !value; });
  }
  const item = (href: string, label: string, icon: IconName, active: boolean) => {
    const link = <Link key={href} href={href} className={`nav-link${active ? " active" : ""}`} aria-label={collapsed ? label : undefined} aria-current={active ? "page" : undefined}><Icon name={icon} size={20} /><span className="nav-label">{label}</span></Link>;
    return collapsed ? <Tip key={href} label={label} side="right">{link}</Tip> : link;
  };
  const visibleNav = NAV.filter(link => can(link.permission) || link.href === "/users" && can("roles.view") || link.href === "/intake" && can("assignment_rules.manage"));
  const setupLinks = visibleNav.filter(link => WORKSPACE_SETUP_PATHS.has(link.href));
  return (
    <aside className={`sidebar${collapsed ? " collapsed" : ""}`}>
      <div className="sidebar-scroll" ref={scrollRef} onScroll={measureOverflow}>
      <div className="sidebar-head">
        <Link href="/" className="brand" aria-label="LeadBerry home"><img className="brand-mark" src="/brand-mark.svg" width="38" height="38" alt="" /><span className="brand-text nav-label"><span className="brand-lead">Lead</span><span className="brand-berry">Berry</span></span></Link>
      </div>
      <span className="nav-section nav-label">Menu</span>
      <nav className="nav" aria-label="Main" ref={navRef} onScroll={measureOverflow}>
        {visibleNav.filter(link => !WORKSPACE_SETUP_PATHS.has(link.href)).map(link => item(link.href, link.label, link.icon, ["/", "/settings"].includes(link.href) ? pathname === link.href : pathname.startsWith(link.href)))}
        {setupLinks.length > 0 && <div className={`nav-setup-group${setupOpen ? " open" : ""}`}>
          <button type="button" className={`nav-link nav-setup-trigger${setupLinks.some(link => link.href === pathname) ? " active" : ""}`} aria-expanded={setupOpen} aria-controls="nav-setup-links" onClick={() => setSetupOpen(value => !value)}>
            <Icon name="settings" size={20} /><span className="nav-label">Workspace setup</span><span className="nav-setup-chevron nav-label"><Icon name="chevron" size={16} /></span>
          </button>
          <div className="nav-setup-links" id="nav-setup-links" hidden={!setupOpen}>{setupLinks.map(link => item(link.href, link.label, link.icon, pathname === link.href))}</div>
        </div>}
      </nav>
      <div className="sidebar-footer">
        <span className="nav-section nav-label">Account</span>
        {item("/account", "My account", "user", pathname === "/account")}
        <div className="sidebar-user">
          <span className="sidebar-user-badge">{identity?.is_owner ? "Owner" : "Member"}</span>
          <span className="sidebar-user-text nav-label">{identity?.is_owner ? "Full access" : "Access by role"}</span>
        </div>
        <Tip label={collapsed ? "Expand sidebar" : "Collapse sidebar"} side="right">
          <button type="button" className="sidebar-toggle" aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"} aria-expanded={!collapsed} onClick={toggle}><Icon name="chevronLeft" size={18} /><span className="nav-label">Collapse</span></button>
        </Tip>
      </div>
      </div>
      {moreOptions && <button type="button" className="sidebar-more" aria-label="Show more navigation options" onClick={showMoreOptions}>
        <span className="nav-label">More options</span><Icon name="chevron" size={16} />
      </button>}
    </aside>
  );
}
