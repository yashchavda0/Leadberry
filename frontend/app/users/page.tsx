"use client";

import { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import Roles from "@/components/Roles";
import { DataTable } from "@/components/ui/data-table";
import { useNotify } from "@/components/Notifications";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import Icon from "@/components/Icon";
import { IconButton } from "@/components/ui/icon-button";
import type { ColumnDef } from "@tanstack/react-table";
import { Collapsible } from "@/components/ui/collapsible";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import ConfirmDialog from "@/components/ConfirmDialog";
import MemberAccessDialog from "@/components/users/MemberAccessDialog";
import RolePicker from "@/components/users/RolePicker";
import PermissionGroups from "@/components/PermissionGroups";
import InvitationTokenDialog from "@/components/InvitationTokenDialog";
import LandingPagePicker from "@/components/LandingPagePicker";
import SelectionPicker from "@/components/SelectionPicker";
import { Guard, useSession } from "@/components/Session";
import { ErrorNotice, Field, Loading, Pagination } from "@/components/Ui";
import { crm, errorMessage, landingPages, type Member, type Permission, type Role, type Scope, type Team } from "@/lib/crm";
import { usePaged, useResource } from "@/lib/hooks";

export default function UsersPage() { return <Suspense fallback={<Loading />}><UserManagement /></Suspense>; }
function UserManagement() {
  const { can, identity } = useSession();
  const params = useSearchParams();
  const tabs = [
    { id: "users", label: "Users", allowed: can("users.view") },
    { id: "teams", label: "Teams", allowed: Boolean(identity?.is_owner && can("users.manage")) },
    { id: "activity", label: "Session activity", allowed: can("audit.view") },
    { id: "roles", label: "Roles", allowed: can("roles.view") },
    { id: "permissions", label: "Permissions", allowed: can("roles.view") },
  ].filter(tab => tab.allowed);
  const active = params.get("tab") || tabs[0]?.id;
  if (!tabs.length) return <Guard permission="users.view"><></></Guard>;
  return <><div className="page-header"><div><span className="eyebrow">YOUR ORGANIZATION</span><h1>User management</h1><p className="muted">Manage users, teams, reporting roles and permissions in one place.</p></div></div>
    <nav className="management-tabs" aria-label="User management sections">{tabs.map(tab => <Link key={tab.id} href={`/users?tab=${tab.id}`} aria-current={active === tab.id ? "page" : undefined}>{tab.label}</Link>)}</nav>
    {!tabs.some(tab => tab.id === active) ? <div className="card"><h2>Access restricted</h2><p>This management section is unavailable for your access.</p></div> : active === "users" ? <Users /> : active === "teams" ? <Teams /> : active === "activity" ? <SessionActivity /> : <Roles key={active} permissionsOnly={active === "permissions"} />}
  </>;
}
function Users() {
  const [showDeactivated, setShowDeactivated] = useState(false);
  const [showDeleted, setShowDeleted] = useState(false);
  const list = usePaged<Member>(`/memberships?include_disabled=${showDeactivated}&include_deleted=${showDeleted}`);
  const roleList = useResource<{ data: Role[] }>("/roles");
  const roleById = new Map((roleList.data?.data || []).map(role => [role.id, role]));
  const memberRoles = (member: Member) => member.role_ids.flatMap(id => roleById.get(id) ?? []);
  const { can, identity } = useSession();
  const [editing, setEditing] = useState<Member | null>(null);
  const [inviting, setInviting] = useState(false);
  const [invitationMember, setInvitationMember] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<Member | null>(null);
  const [busy, setBusy] = useState(false);
  const notify = useNotify();
  async function deleteUser() {
    if (!deleting) return;
    setBusy(true);
    try {
      await crm(`/memberships/${deleting.id}`, { method: "DELETE" });
      notify.success(`${deleting.display_name} no longer has access. Their leads and history are kept.`, { title: "User deleted" });
      setDeleting(null); setEditing(null); list.reload();
    } catch (error) { notify.error(errorMessage(error), { title: "User could not be deleted" }); }
    finally { setBusy(false); }
  }
  return <><div className="page-header"><div><h2>Users</h2><p className="muted">Invite colleagues, assign roles and select their landing pages.</p></div>{can("users.manage") && <button className="btn btn-primary" onClick={() => { setInviting(true); setEditing(null); }}>+ Invite user</button>}</div>
    <ErrorNotice error={list.error} />
    {deleting && <ConfirmDialog title={`Delete ${deleting.display_name}?`} message="Their workspace access and sessions will end. Their user record, leads and history will be retained for administrators. This action cannot be undone." confirmLabel="Delete user" tone="danger" busy={busy} onCancel={() => setDeleting(null)} onConfirm={() => void deleteUser()} />}
    {inviting && <InviteEditor onClose={() => { setInviting(false); list.reload(); }} onCreated={identity?.is_owner ? memberId => { setInviting(false); setInvitationMember(memberId); list.reload(); } : undefined} />}
    {identity?.is_owner && invitationMember && <InvitationTokenDialog key={invitationMember} memberId={invitationMember} onClose={() => { setInvitationMember(null); list.reload(); }} />}
    {editing && <MemberAccessDialog key={editing.id} member={editing} onClose={() => { setEditing(null); list.reload(); }} />}
    <div className="user-list-filters" aria-label="User visibility filters">
      <span className="user-list-filters-label">Include users</span>
      <label className="user-visibility-toggle">
        <input type="checkbox" checked={showDeactivated} onChange={event => setShowDeactivated(event.target.checked)} />
        <span className="user-visibility-check" aria-hidden="true"><Icon name="check" size={13} /></span>
        <span>Deactivated</span>
      </label>
      {can("users.manage") && <label className="user-visibility-toggle">
        <input type="checkbox" checked={showDeleted} onChange={event => setShowDeleted(event.target.checked)} />
        <span className="user-visibility-check" aria-hidden="true"><Icon name="check" size={13} /></span>
        <span>Deleted</span>
      </label>}
    </div>
    <DataTable data={list.data?.data} rowKey={member => member.id} list={list}
      columns={[
        { id: "name", meta: { width: "200px" }, header: "Name", accessorFn: member => member.display_name, enableSorting: true, cell: ({ row }) => <strong className="user-name-cell">{row.original.display_name}</strong> },
        { id: "email", meta: { width: "250px" }, header: "Email", accessorFn: member => member.email, enableSorting: true },
        { id: "role", meta: { width: "190px" }, header: "Role", enableSorting: false, cell: ({ row }) => { const member = row.original; return <div className="user-role-cell">{member.is_owner ? <Badge>Owner</Badge> : memberRoles(member).map(role => role.name).join(", ") || "—"}{member.id === identity?.membership_id && <Badge variant="info">You</Badge>}</div>; } },
        { id: "level", meta: { width: "70px", align: "center" }, header: "Level", enableSorting: false, cell: ({ row }) => row.original.is_owner ? "—" : memberRoles(row.original).length ? Math.min(...memberRoles(row.original).map(role => role.level)) : "—" },
        { id: "status", meta: { width: "116px" }, header: "Status", accessorFn: member => member.status, enableSorting: true, cell: ({ row }) => <Badge variant={row.original.status === "active" ? "success" : "outline"}>{row.original.status}</Badge> },
        { id: "rights", meta: { width: "190px" }, header: "Rights", enableSorting: false, cell: ({ row }) => row.original.is_owner ? "Full Owner access" : `${row.original.visibility_override || "From roles"} / ${Object.keys(row.original.permission_overrides).length} overrides` },
        { id: "reporting", meta: { width: "170px" }, header: "Reporting to", enableSorting: false, cell: ({ row }) => row.original.is_owner ? "—" : [...new Set(memberRoles(row.original).map(role => role.reports_to_name).filter((name): name is string => Boolean(name)))].join(", ") || "—" },
        { id: "actions", meta: { width: "120px", align: "right" }, header: "Actions", enableSorting: false, cell: ({ row }) => {
          const member = row.original;
          const invited = member.status === "invited";
          const canManage = can("users.manage") && (!member.is_owner || identity?.is_owner);
          return <div className="actions user-row-actions">
            {identity?.is_owner && invited && <IconButton variant="outline" label="View invitation token" onClick={() => setInvitationMember(member.id)}><Icon name="external" /></IconButton>}
            {canManage && !invited && member.status !== "deleted" && <IconButton variant="outline" label="Edit access" onClick={() => { setEditing(member); setInviting(false); setDeleting(null); }}><Icon name="edit" /></IconButton>}
            {canManage && member.status !== "deleted" && member.id !== identity?.membership_id && <IconButton variant="destructive" label="Delete user" onClick={() => setDeleting(member)}><Icon name="trash" /></IconButton>}
          </div>;
        } },
      ] satisfies ColumnDef<Member, unknown>[]} />
  </>;
}
type SessionActivityRow = {
  membership_id: string; display_name: string; email: string; is_owner: boolean;
  login_at: string; logout_at: string | null; active_seconds: number;
  last_activity_at: string | null; server_time: string; session_count: number; active_sessions: number;
  sessions: { id: string; login_at: string; logout_at: string | null; active_seconds: number; end_reason: string | null }[];
};
function duration(value: number) {
  const safe = Number.isFinite(value) ? value : 0;
  const seconds = Math.max(0, Math.floor(safe));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const remainder = seconds % 60;
  return hours ? `${hours}h ${minutes}m ${remainder}s` : `${minutes}m ${remainder}s`;
}
function liveSeconds(row: SessionActivityRow, now: number, clockOffset: number) {
  const stored = Number(row.active_seconds);
  const active = Number.isFinite(stored) ? stored : 0;
  if (!row.active_sessions) return active;
  const lastActivity = new Date(row.last_activity_at || "").getTime();
  if (!Number.isFinite(lastActivity) || !Number.isFinite(clockOffset)) return active;
  const pending = Math.min(60, Math.max(0, (now + clockOffset - lastActivity) / 1000));
  return active + Math.floor(pending);
}
function SessionActivity() {
  const [day, setDay] = useState("");
  const [employee, setEmployee] = useState("");
  const [status, setStatus] = useState("all");
  const [now, setNow] = useState(Date.now());
  const [clockOffset, setClockOffset] = useState(0);
  const members = useResource<{ data: Member[] }>("/memberships");
  const query = new URLSearchParams();
  if (day) query.set("day", day);
  if (employee) query.set("membership_id", employee);
  if (status !== "all") query.set("status", status);
  const report = useResource<{ date: string; timezone: string; data: SessionActivityRow[] }>(`/memberships/session-activity${query.toString() ? `?${query}` : ""}`, true);
  const rows = report.data?.data || [];
  useEffect(() => {
    if (rows[0]) setClockOffset(new Date(rows[0].server_time).getTime() - Date.now());
  }, [rows]);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    const refresh = window.setInterval(report.reload, 15000);
    return () => { window.clearInterval(timer); window.clearInterval(refresh); };
  }, [report.reload]);
  const total = rows.reduce((sum, row) => sum + liveSeconds(row, now, clockOffset), 0);
  const activityCount = rows.reduce((sum, row) => sum + Number(row.session_count || 0), 0);
  const employees = (members.data?.data || []).filter(member => member.status === "active" && !member.is_owner);
  return <section className="card session-activity-panel"><div className="page-header"><div><h2>Employee session activity</h2><p className="muted">Daily login and session duration in {report.data?.timezone || "the workspace timezone"}.</p></div><Button type="button" variant="outline" disabled={report.loading} onClick={report.reload}><Icon name="refresh" />{report.loading ? "Refreshing..." : "Refresh"}</Button></div>
    <div className="session-activity-filters"><Field label="Date"><input className="input" type="date" value={day || report.data?.date || ""} onChange={event => setDay(event.target.value)} /></Field><Field label="Employee"><select className="input" value={employee} onChange={event => setEmployee(event.target.value)}><option value="">All employees</option>{employees.map(member => <option key={member.id} value={member.id}>{member.display_name} ({member.email})</option>)}</select></Field><Field label="Status"><select className="input" value={status} onChange={event => setStatus(event.target.value)}><option value="all">All</option><option value="active">Active now</option><option value="offline">Offline</option></select></Field></div>
    <ErrorNotice error={report.error} />
    <div className="session-activity-summary">
      <div className="session-summary-item"><span className="session-summary-icon"><Icon name="users" size={18} /></span><span className="session-summary-copy"><span>Employees</span><strong>{rows.length}</strong></span></div>
      <div className="session-summary-item"><span className="session-summary-icon"><Icon name="history" size={18} /></span><span className="session-summary-copy"><span>Activity count</span><strong>{activityCount}</strong></span></div>
      <div className="session-summary-item session-summary-duration"><span className="session-summary-icon"><Icon name="clock" size={18} /></span><span className="session-summary-copy"><span>Total duration</span><strong>{duration(total)}</strong></span></div>
    </div>
    {report.loading && !rows.length ? <Loading /> : <div className="session-activity-table-wrap"><table className="lead-attribute-table session-activity-table"><thead><tr className="lead-attribute-columns-head"><th>Employee</th><th>First login</th><th>Last logout</th><th>Activity count</th><th>Total duration</th><th>Status</th></tr></thead><tbody>{rows.length ? rows.map(row => <tr key={row.membership_id}><td><div className="session-employee"><span className="session-employee-avatar" aria-hidden="true">{row.display_name.trim().charAt(0).toUpperCase() || "?"}</span><div><strong>{row.display_name}</strong><small className="muted">{row.email}</small></div></div><details className="session-details"><summary>View {row.session_count === 1 ? "session" : "sessions"}</summary><ol>{(row.sessions || []).map(session => <li key={session.id}><span>{formatDateTime(session.login_at, report.data?.timezone || "UTC")} to {session.logout_at ? formatDateTime(session.logout_at, report.data?.timezone || "UTC") : "In progress"}</span><small>{duration(Number(session.active_seconds))} active{session.end_reason ? ` - ${session.end_reason.replaceAll("_", " ")}` : ""}</small></li>)}</ol></details></td><td data-label="First login">{formatDateTime(row.login_at, report.data?.timezone || "UTC")}</td><td data-label="Last logout">{row.logout_at ? formatDateTime(row.logout_at, report.data?.timezone || "UTC") : "—"}</td><td data-label="Activity count"><span className="session-count">{row.session_count}</span></td><td data-label="Total duration" className="session-duration" aria-live="off">{duration(liveSeconds(row, now, clockOffset))}</td><td data-label="Status"><Badge variant={row.active_sessions ? "success" : "outline"}>{row.active_sessions ? "Active now" : "Offline"}</Badge></td></tr>) : <tr><td colSpan={6} className="lead-attribute-empty">No employee activity for these filters.</td></tr>}</tbody></table></div>}
  </section>;
}
function formatDateTime(value: string, timeZone: string) { return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short", timeZone }).format(new Date(value)); }
function InviteEditor({ onClose, onCreated }: { onClose: () => void; onCreated?: (memberId: string) => void }) {
  const [roles, setRoles] = useState<string[]>([]);
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState(false);
  const notify = useNotify();
  async function invite(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true);
    const values = new FormData(event.currentTarget);
    try {
      const result = await crm<{ membership_id: string; invitation_token: string }>("/invitations", { method: "POST", body: JSON.stringify({ email: values.get("email"), display_name: values.get("display_name"), role_ids: roles, visibility_override: values.get("visibility_override") || null, landing_page: values.get("landing_page") || null }) });
      if (onCreated) onCreated(result.membership_id);
      else setToken(result.invitation_token);
      notify.success("Deliver the token privately before it expires.", { title: "Invitation created" });
    } catch (error) { notify.error(errorMessage(error), { title: "Invitation could not be created" }); }
    finally { setBusy(false); }
  }
  if (token) return <Dialog open onOpenChange={open => { if (!open) { setToken(""); onClose(); } }}><DialogContent size="md"><DialogHeader><DialogTitle>Invitation ready</DialogTitle><DialogDescription>Deliver this token privately. It expires in 48 hours and is shown only here. Email delivery is not implemented.</DialogDescription></DialogHeader><Field label="Private invitation token"><textarea className="input mono" readOnly value={token} rows={4} autoComplete="off" /></Field><p className="small muted">Ask the user to open <code>/accept-invite</code> and paste this token. Do not put it in a URL or public message.</p><div className="form-actions"><button className="btn btn-primary" onClick={() => { setToken(""); onClose(); }}>Done / hide token</button></div></DialogContent></Dialog>;
  return <Dialog open onOpenChange={open => { if (!open) onClose(); }}><DialogContent size="xl" className="ui-dialog-split" hideClose><form className="split-form" onSubmit={invite}>
    <header className="split-head"><span className="org-avatar" aria-hidden="true"><Icon name="plus" size={22} /></span><div><DialogTitle>Invite a team member</DialogTitle><DialogDescription>They receive a private token to join your workspace.</DialogDescription></div><button type="button" className="ui-dialog-close" aria-label="Close" onClick={onClose}><Icon name="close" /></button></header>
    <div className="split-body invite-body">
      <section><h3 className="split-heading">Details</h3><div className="form-grid single"><Field label="Display name"><input className="input" name="display_name" required maxLength={200} /></Field><Field label="Email"><input className="input" name="email" type="email" required /></Field><Field label="Lead visibility override"><select className="select" name="visibility_override"><option value="">Use role scope</option><option value="own">Own leads</option><option value="team">Team leads</option><option value="all">All leads</option></select></Field><LandingPagePicker /></div></section>
      <section><h3 className="split-heading">Roles</h3><RolePicker values={roles} onChange={setRoles} /><p className="small muted">Submitting an existing invited email reissues its invitation and invalidates the previous token.</p></section>
    </div>
    <footer className="split-foot"><span className="small muted">{roles.length} {roles.length === 1 ? "role" : "roles"} selected</span><div><Button type="button" variant="outline" onClick={onClose}>Cancel</Button><Button type="submit" disabled={busy}>{busy ? "Creating..." : "Create invitation"}</Button></div></footer>
  </form></DialogContent></Dialog>;
}
function Teams() {
  const list = usePaged<Team>("/teams");
  const [editing, setEditing] = useState<Team | "new" | null>(null);
  return <section className="card"><div className="page-header"><div><h2>Organization teams</h2><p className="small muted">Only Owners manage team membership. Team scope includes leads explicitly assigned to a member's active teams.</p></div><button className="btn" onClick={() => setEditing("new")}>+ Create team</button></div><ErrorNotice error={list.error} />{editing && <TeamEditor key={typeof editing === "string" ? "new" : editing.id} team={typeof editing === "string" ? undefined : editing} onClose={() => { setEditing(null); list.reload(); }} />}{list.loading ? <Loading /> : list.data?.data.map(team => <div className="source-row" key={team.id}><span>{team.name} <span className="badge">{team.is_active ? "Active" : "Inactive"}</span></span><span className="muted">{team.membership_ids.length} members</span><button className="btn" onClick={() => setEditing(team)}>Edit</button></div>)}<Pagination list={list} /></section>;
}
function TeamEditor({ team, onClose }: { team?: Team; onClose: () => void }) {
  const [members, setMembers] = useState(team?.membership_ids || []);
  const [routingMembers, setRoutingMembers] = useState(team?.routing_membership_ids ?? team?.membership_ids ?? []);
  const [busy, setBusy] = useState(false);
  const notify = useNotify();
  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true);
    const values = new FormData(event.currentTarget);
    try { await crm(team ? `/teams/${team.id}` : "/teams", { method: team ? "PUT" : "POST", body: JSON.stringify({ name: values.get("name"), is_active: values.get("is_active") === "on", membership_ids: members, routing_membership_ids: routingMembers.filter(member => members.includes(member)) }) }); notify.success(`${values.get("name")} ${team ? "updated" : "created"}.`, { title: team ? "Team updated" : "Team created" }); onClose(); }
    catch (error) { notify.error(errorMessage(error), { title: "Team could not be saved" }); }
    finally { setBusy(false); }
  }
  return <form className="editor-card" onSubmit={save}><h3>{team ? "Edit team" : "Create team"}</h3><Field label="Team name"><input className="input" name="name" required maxLength={100} defaultValue={team?.name || ""} /></Field><label className="check-row"><input type="checkbox" name="is_active" defaultChecked={team?.is_active ?? true} />Active</label><SelectionPicker label="Team access (maximum 200)" path="/memberships" values={members} onChange={values => { setMembers(values); setRoutingMembers(current => current.filter(member => values.includes(member))); }} /><SelectionPicker label="Receive automatic assignments" path="/memberships" values={routingMembers} allowedIds={members} onChange={setRoutingMembers} /><p className="small muted">Team access lets someone see this team’s leads. Automatic assignment is separate and only includes selected, active members who can view leads.</p><div className="form-actions"><button className="btn" type="button" onClick={onClose}>Cancel</button><button className="btn btn-primary" disabled={busy}>{busy ? "Saving..." : "Save team"}</button></div></form>;
}
