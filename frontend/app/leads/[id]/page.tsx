"use client";

import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState, type CSSProperties } from "react";
import DOMPurify from "isomorphic-dompurify";
import { Copy } from "lucide-react";
import LeadSectionEditor from "@/components/lead-form/LeadSectionEditor";
import ChoiceControl from "@/components/lead-form/ChoiceControl";
import LeadAccess from "@/components/leads/LeadAccess";
import LeadExport from "@/components/leads/LeadExport";
import LeadNavigation from "@/components/leads/LeadNavigation";
import RelatedLeads from "@/components/leads/RelatedLeads";
import { equalAnswer, hasAnswer, identity, leadAnswers, visible as fieldVisible, type Answer, type FormSchema, type PublishedForm } from "@/lib/lead-form";
import FollowUpHistory from "@/components/follow-ups/FollowUpHistory";
import LeadActivities from "@/components/LeadActivities";
import LeadAssignmentPicker from "@/components/LeadAssignmentPicker";
import FollowUpDateTime, { localNowDateTime } from "@/components/FollowUpDateTime";
import ConfirmDialog from "@/components/ConfirmDialog";
import { Guard, useSession } from "@/components/Session";
import Icon from "@/components/Icon";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ErrorNotice, Loading } from "@/components/Ui";
import { useNotify } from "@/components/Notifications";
import { crm, errorMessage, formatDate, type Lead, type LeadCustomField, type Status } from "@/lib/crm";
import { useResource } from "@/lib/hooks";

type StatusHistoryEntry = {
  id: string;
  from_status: string;
  to_status: string;
  note: string | null;
  actor_name: string;
  created_at: string;
};

type StatusOption = Status & { required_fields?: string[] };

type LeadEnquiry = {
  id: string;
  product: string;
  enquiry: string | null;
  source_provider: string;
  received_at: string;
  created_at: string;
  reviewed_at: string | null;
  reviewed_by: string | null;
  snapshot_available?: boolean;
  custom_fields?: { key: string; label: string; value: string | number | boolean | string[] | null }[];
};

const COMMON_STATUS_COUNT = 12;

function localDateTime(value: string | null) {
  if (!value) return "";
  const date = new Date(value);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

export default function LeadPage() { const { id } = useParams<{ id: string }>(); return <Guard permission="leads.view"><Detail key={id} /></Guard>; }
function Detail() {
  const { id } = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const returnTo = searchParams.get("returnTo");
  const requestedTab = searchParams.get("tab");
  const backHref = returnTo === "/leads" || returnTo?.startsWith("/leads?") ? returnTo : "/leads";
  const resource = useResource<Lead>(`/leads/${encodeURIComponent(id)}`);
  const { can, identity: sessionIdentity } = useSession();
  const statusOptions = useResource<{ statuses: StatusOption[]; custom_fields: LeadCustomField[] }>(can("leads.edit") ? "/leads/options" : null);
  const statusHistory = useResource<{ data: StatusHistoryEntry[] }>(`/leads/${encodeURIComponent(id)}/status-history`);
  const enquiries = useResource<{ data: LeadEnquiry[] }>(`/leads/${encodeURIComponent(id)}/enquiries`);
  const [activeTab, setActiveTab] = useState(() => ["details", "activity", "follow-up", "enquiry", "repeated"].includes(requestedTab || "") ? requestedTab! : "details");
  const [detailSection, setDetailSection] = useState("lead");
  const [selectedStatusId, setSelectedStatusId] = useState("");
  const [statusNote, setStatusNote] = useState("");
  const [statusExpanded, setStatusExpanded] = useState(false);
  const [nextFollowUpAt, setNextFollowUpAt] = useState("");
  const [statusBusy, setStatusBusy] = useState(false);
  const [assignedMembershipId, setAssignedMembershipId] = useState("");
  const [assignedMembershipName, setAssignedMembershipName] = useState("");
  const [teamId, setTeamId] = useState("");
  const [teamName, setTeamName] = useState("");
  const [assignmentBusy, setAssignmentBusy] = useState(false);
  const [confirmReassignment, setConfirmReassignment] = useState(false);
  const [busy, setBusy] = useState(false);
  const [detailsDirty, setDetailsDirty] = useState(false);
  const [sectionDirty, setSectionDirty] = useState(false);
  const [activityDirty, setActivityDirty] = useState(false);
  const [detailsBusy, setDetailsBusy] = useState(false);
  const [sectionBusy, setSectionBusy] = useState(false);
  const [activityBusy, setActivityBusy] = useState(false);
  const notify = useNotify();
  const lead = resource.data;
  const formQuery = new URLSearchParams();
  if (lead?.team_id) formQuery.set("team_id", lead.team_id);
  if (lead) {
    formQuery.set("form_scope", lead.form_team_id ? "team" : "organization");
    if (lead.form_team_id) formQuery.set("form_team_id", lead.form_team_id);
    if ((lead.form_revision || 0) > 0) formQuery.set("revision", String(lead.form_revision));
  }
  const publishedForm = useResource<PublishedForm>(
    lead
      ? `/lead-form?${formQuery.toString()}`
      : null,
  );
  const isRepeated = Boolean(lead && (lead.duplicate_lead_count ?? 0) > 1);
  const currentRelatedForm = useResource<PublishedForm & { form_team_id?: string | null }>(
    isRepeated && activeTab === "repeated" && lead && !lead.pii_redacted
      ? `/lead-form${lead.team_id ? `?team_id=${encodeURIComponent(lead.team_id)}` : ""}`
      : null,
  );
  const relatedFields = new Map((publishedForm.data?.definition.fields ?? []).map(field => [`${field.source}:${field.key}`, field]));
  if ((currentRelatedForm.data?.form_team_id ?? null) === (lead?.form_team_id ?? null)) {
    for (const field of currentRelatedForm.data?.definition.fields ?? []) relatedFields.set(`${field.source}:${field.key}`, field);
  }
  useEffect(() => {
    setActiveTab(["details", "activity", "follow-up", "enquiry", "repeated"].includes(requestedTab || "") ? requestedTab! : "details");
  }, [id, requestedTab]);
  useEffect(() => {
    if (lead) {
      setSelectedStatusId(lead.status_id);
      setNextFollowUpAt(localDateTime(lead.next_follow_up_at) || localNowDateTime());
      setAssignedMembershipId(lead.assigned_membership_id || "");
      setAssignedMembershipName(lead.assignee || "");
      setTeamId(lead.team_id || "");
      setTeamName(lead.team_name || "");
    }
  }, [lead?.id, lead?.status_id, lead?.next_follow_up_at, lead?.row_version, lead?.assigned_membership_id, lead?.assignee, lead?.team_id, lead?.team_name]);
  const targetStatus = statusOptions.data?.statuses.find(status => status.id === selectedStatusId);
  const needsFollowUpTime = targetStatus?.required_fields?.includes("next_follow_up_at") === true;
  const allStatuses = statusOptions.data?.statuses ?? [];
  const visibleStatuses = statusExpanded ? allStatuses : allStatuses.slice(0, COMMON_STATUS_COUNT);
  const assignmentChanged = Boolean(lead && (
    assignedMembershipId !== (lead.assigned_membership_id || "")
    || teamId !== (lead.team_id || "")
  ));
  const sanitizedEnquiry = lead && !lead.pii_redacted
    ? DOMPurify.sanitize(lead.enquiry || "", {
      ALLOWED_TAGS: ["a", "b", "blockquote", "br", "caption", "code", "dd", "div", "dl", "dt", "em", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "i", "li", "ol", "p", "pre", "s", "span", "strong", "sub", "sup", "table", "tbody", "td", "th", "thead", "tr", "u", "ul"],
      ALLOWED_ATTR: ["href", "title", "colspan", "rowspan"],
    })
    : "";

  async function archive() {
    if (!lead) return;
    const action = lead.archived_at ? "restore" : "archive";
    if (!window.confirm(`${action === "archive" ? "Archive" : "Restore"} this lead?`)) return;
    setBusy(true);
    try { await crm(`/leads/${id}/${action}`, { method: "POST", body: JSON.stringify({ row_version: lead.row_version }) }); resource.reload(); notify.success(`${lead.name} ${action === "archive" ? "archived" : "restored"}.`); }
    catch (error) { notify.error(errorMessage(error), { title: `Lead could not be ${action === "archive" ? "archived" : "restored"}` }); }
    finally { setBusy(false); }
  }

  async function saveStatus(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!lead || !selectedStatusId || !statusNote.trim()) return;
    setStatusBusy(true);
    try {
      await crm(`/leads/${id}/status`, {
        method: "POST",
        body: JSON.stringify({
          status_id: selectedStatusId,
          note: statusNote.trim(),
          ...(needsFollowUpTime ? { next_follow_up_at: nextFollowUpAt ? new Date(nextFollowUpAt).toISOString() : null } : {}),
          row_version: lead.row_version,
        }),
      });
      setStatusNote("");
      notify.success("Lead status updated.");
      resource.reload();
      statusHistory.reload();
    } catch (error) {
      notify.error(errorMessage(error), { title: "Status could not be updated" });
    } finally {
      setStatusBusy(false);
    }
  }

  async function saveAssignment() {
    if (!lead || !assignmentChanged) return;
    setAssignmentBusy(true);
    try {
      await crm(`/leads/${id}/assignment`, {
        method: "PUT",
        body: JSON.stringify({
          assigned_membership_id: assignedMembershipId || null,
          team_id: teamId || null,
          row_version: lead.row_version,
        }),
      });
      setConfirmReassignment(false);
      notify.success("Lead assignment updated.");
      resource.reload();
    } catch (error) {
      notify.error(errorMessage(error), { title: "Lead could not be reassigned" });
    } finally {
      setAssignmentBusy(false);
    }
  }

  function requestAssignmentSave() {
    if (!lead || !assignmentChanged) return;
    if (lead.assigned_membership_id || lead.team_id) {
      setConfirmReassignment(true);
      return;
    }
    void saveAssignment();
  }

  return <div className="lead-detail-page">
    <div className="lead-detail-navigation-row">
      <Button variant="outline" size="icon" asChild className="lead-back-link"><Link href={backHref} aria-label="Back to leads" title="Back to leads"><Icon name="chevronLeft" /></Link></Button>
      {lead && searchParams.get("nav") === "1" && returnTo && sessionIdentity && <LeadNavigation leadId={id} storageKey={`crm-lead-page:${sessionIdentity.organization_id}:${sessionIdentity.user_id}:${sessionIdentity.membership_id}`} returnTo={backHref} dirty={detailsDirty || sectionDirty || activityDirty || Boolean(statusNote.trim()) || Boolean(lead && selectedStatusId && selectedStatusId !== lead.status_id) || assignmentChanged} disabled={busy || statusBusy || assignmentBusy || detailsBusy || sectionBusy || activityBusy} />}
    </div>
    <ErrorNotice error={resource.error} />
    {resource.loading && <Loading />}
    {resource.error && <Button variant="outline" onClick={resource.reload}>Reload lead</Button>}
    {lead && <>
      {confirmReassignment && <ConfirmDialog
        title="Confirm lead reassignment"
        message={<span>Change this lead from <strong>{lead.assignee || "Unassigned"}</strong> / <strong>{lead.team_name || "No team"}</strong> to <strong>{assignedMembershipName || "Unassigned"}</strong> / <strong>{teamName || "No team"}</strong>?</span>}
        confirmLabel="Confirm reassignment"
        tone="primary"
        busy={assignmentBusy}
        onCancel={() => setConfirmReassignment(false)}
        onConfirm={() => void saveAssignment()}
      />}
      <div className="lead-detail-heading">
        <Card className="lead-identity-card">
          <div className="lead-identity-title">
            <span className="lead-avatar" aria-hidden="true">{lead.name.trim().charAt(0).toUpperCase() || "L"}</span>
            <div className="lead-identity-copy">
              <span className="eyebrow">{lead.source_provider.toUpperCase()} LEAD</span>
              <h1>{lead.name}</h1>
              <p>{lead.company || "No company"}</p>
            </div>
          </div>
          <div className="lead-identity-contact">
            <div><span>Email</span><strong>{lead.pii_redacted ? "Restricted" : lead.email || "Not provided"}</strong></div>
            <div><span>Phone</span><strong>{lead.pii_redacted ? "Restricted" : lead.phone || "Not provided"}</strong></div>
          </div>
          <div className="lead-identity-meta">
            <span>Received <strong>{formatDate(lead.received_at)}</strong></span>
            <span>Updated <strong>{formatDate(lead.updated_at)}</strong></span>
          </div>
        </Card>
        <Card className="lead-overview-card">
          <div className="lead-overview-item"><span>Lead status</span><div className="lead-overview-status"><Badge dot className="lead-status-pill" style={{ "--lead-status-color": lead.status_color } as CSSProperties}>{lead.status}</Badge>{isRepeated && <Badge className="lead-detail-repeat-badge">Repeated lead</Badge>}</div></div>
          <div className="lead-overview-item"><span>Lead owner</span><strong>{lead.assignee || "Unassigned"}</strong></div>
          <div className="lead-overview-item"><span>Next follow-up</span><strong>{formatDate(lead.next_follow_up_at)}</strong></div>
          <div className="lead-overview-item"><span>Lead source</span><strong>{lead.source_account_name || lead.source_provider}</strong></div>
          <div className="lead-overview-product">
            <div><span className="field-label">Product enquiry</span><strong>{lead.product || "Product not specified"}</strong></div>
            <Button variant="link" size="sm" onClick={() => setActiveTab("enquiry")}>View enquiry</Button>
          </div>
          {lead.archived_at && <Badge variant="outline" className="lead-archived-label">Archived</Badge>}
          <div className="lead-detail-actions">
            <Button variant="outline" size="sm" onClick={resource.reload}>Reload</Button>
            <LeadExport leadId={lead.id} />
            {can("leads.create") && !lead.archived_at && <Button variant="outline" size="sm" asChild><Link href={`/leads/new?copy_from=${encodeURIComponent(lead.id)}`}><Copy size={16} />Copy lead</Link></Button>}
            {can("users.manage") && can("leads.share") && <LeadAccess key={lead.id} leadId={lead.id} />}
            {can(lead.archived_at ? "leads.restore" : "leads.archive") && <Button variant="outline" size="sm" disabled={busy} onClick={archive}>{lead.archived_at ? "Restore" : "Archive"}</Button>}
          </div>
        </Card>
      </div>
      <>
        <div className="lead-quick-actions">
        {can("leads.assign") && !lead.archived_at && <section className="lead-status-editor lead-assignment-editor">
          <div className="lead-status-editor-heading">
            <div className="lead-status-editor-title"><span className="eyebrow">OWNERSHIP</span><h2>Assign lead</h2></div>
            <div className="lead-current-status"><span className="field-label">Current assignment</span><strong>{lead.assignee || "Unassigned"} · {lead.team_name || "No team"}</strong></div>
          </div>
          <div className="form-grid">
            <LeadAssignmentPicker path="/leads/assignees" label="Assigned user" value={assignedMembershipId} initialLabel={lead.assignee || undefined} onChange={(value, name) => { setAssignedMembershipId(value); setAssignedMembershipName(name); }} />
            <LeadAssignmentPicker path="/teams" label="Assigned team" value={teamId} initialLabel={lead.team_name || undefined} emptyLabel="No team" onChange={(value, name) => { setTeamId(value); setTeamName(name); }} />
          </div>
          <div className="lead-status-editor-footer">
            <span className="small muted">Assign a user, team, or both.</span>
            <Button disabled={!assignmentChanged || assignmentBusy} onClick={requestAssignmentSave}>{assignmentBusy ? "Saving..." : lead.assigned_membership_id || lead.team_id ? "Update assignment" : "Assign lead"}</Button>
          </div>
        </section>}
        {can("leads.edit") && !lead.archived_at ? <form className="lead-status-editor" onSubmit={saveStatus}>
          <div className="lead-status-editor-heading">
            <div className="lead-status-editor-title"><span className="eyebrow">LEAD WORKFLOW</span><h2>Update status</h2></div>
            <div className="lead-current-status"><span className="field-label">Current status</span><Badge dot className="lead-status-pill" style={{ "--lead-status-color": lead.status_color } as CSSProperties}>{lead.status}</Badge></div>
          </div>
          {statusOptions.error ? <ErrorNotice error={statusOptions.error} /> : statusOptions.loading ? <Loading /> : <>
            <div className="lead-status-field">
              <span className="lead-status-select-label" id="lead-status-chips-label">New status</span>
              {allStatuses.length ? <>
                <div className="lead-status-chips" role="radiogroup" aria-labelledby="lead-status-chips-label">
                  {visibleStatuses.map(status => <button type="button" key={status.id} role="radio" aria-checked={selectedStatusId === status.id} className={selectedStatusId === status.id ? "lead-status-chip is-selected" : "lead-status-chip"} style={{ "--status-color": status.color } as CSSProperties} onClick={() => setSelectedStatusId(status.id)} disabled={statusBusy}>
                    <span className="lead-status-choice-dot" />{status.name}
                  </button>)}
                </div>
                {allStatuses.length > COMMON_STATUS_COUNT && <button type="button" className="lead-status-chip-more" aria-expanded={statusExpanded} onClick={() => setStatusExpanded(value => !value)}>{statusExpanded ? "Show fewer statuses" : `View ${allStatuses.length - COMMON_STATUS_COUNT} more statuses`}</button>}
              </> : <p className="muted">No active statuses are available.</p>}
            </div>
            <div className={needsFollowUpTime ? "lead-status-followup" : "lead-status-followup is-hidden"} aria-hidden={!needsFollowUpTime}>
              <FollowUpDateTime value={nextFollowUpAt} onChange={setNextFollowUpAt} required={needsFollowUpTime} disabled={statusBusy || !needsFollowUpTime} />
            </div>
            <label className="lead-status-note" htmlFor="lead-status-note"><span className="lead-status-note-title">Note <span aria-hidden="true">*</span></span>
              <textarea id="lead-status-note" className="input" value={statusNote} onChange={event => setStatusNote(event.target.value)} maxLength={2000} rows={3} required disabled={statusBusy} />
            </label>
            <div className="lead-status-editor-footer">
              {selectedStatusId === lead.status_id
                ? <span className="small muted">Already in <strong>{lead.status}</strong></span>
                : <span className="small muted">Changing to <strong>{allStatuses.find(status => status.id === selectedStatusId)?.name || lead.status}</strong></span>}
              <Button type="submit" disabled={statusBusy || !statusNote.trim() || !selectedStatusId || selectedStatusId === lead.status_id}>{statusBusy ? "Updating..." : "Update status"}</Button>
            </div>
          </>}
        </form> : <div className="lead-status-footer"><span>Current lead status</span><Badge dot className="lead-status-pill" style={{ "--lead-status-color": lead.status_color } as CSSProperties}>{lead.status}</Badge></div>}
        </div>
        <Tabs value={activeTab === "repeated" && !isRepeated ? "details" : activeTab} onValueChange={setActiveTab} className="lead-detail-tabs-root">
          <TabsList aria-label="Lead information" className="lead-detail-tabs">
            <TabsTrigger value="details">Lead Details</TabsTrigger>
            <TabsTrigger value="activity">Timeline</TabsTrigger>
            <TabsTrigger value="follow-up">Follow up &amp; Notes</TabsTrigger>
            <TabsTrigger value="enquiry">Enquiry</TabsTrigger>
            {isRepeated && <TabsTrigger value="repeated">Repeated Leads</TabsTrigger>}
          </TabsList>
          <TabsContent value="details" className="lead-detail-content">
            <ErrorNotice error={publishedForm.error} onRetry={publishedForm.reload} what="lead form" />
            {publishedForm.loading ? <Loading /> : publishedForm.data && <Tabs value={detailSection} onValueChange={setDetailSection} className="lead-detail-subtabs-root">
              <TabsList aria-label="Lead detail sections" className="lead-detail-subtabs">
                <TabsTrigger value="lead">Lead Details</TabsTrigger>
                {publishedForm.data.definition.sections.filter(section => section.id !== "lead").map(section => <TabsTrigger key={section.id} value={section.id}>{section.label}</TabsTrigger>)}
              </TabsList>
              <TabsContent value="lead" className="lead-detail-subcontent">
                {can("leads.edit") && !lead.archived_at
                  ? <LeadDetailsEditor lead={lead} customFields={statusOptions.data?.custom_fields ?? []} onSaved={resource.reload} onDirtyChange={setDetailsDirty} onBusyChange={setDetailsBusy} />
                  : <div className="lead-attribute-columns"><LeadAttributeTable title="Contact details" items={[["Name", lead.name], ["Company", lead.company || "-"], ["Email", lead.pii_redacted ? "Restricted" : lead.email || "-"], ["Phone", lead.pii_redacted ? "Restricted" : lead.phone || "-"], ["City", lead.city || "-"], ["State", lead.state || "-"], ["Address", lead.pii_redacted ? "Restricted" : lead.address || "-"]]} /><LeadAttributeTable title="Lead details" items={[["Product", lead.product || "-"], ["Enquiry", lead.pii_redacted ? "Restricted" : lead.enquiry || "-"], ...savedCustomDetails(lead, publishedForm.data.definition), ["Status", lead.status], ["Lead owner", lead.assignee || "Unassigned"], ["Team", lead.team_name || "-"], ["Next follow-up", formatDate(lead.next_follow_up_at)], ["Source", lead.source_account_name || lead.source_provider], ["Received", formatDate(lead.received_at)], ["Last updated", formatDate(lead.updated_at)], ["Tags", lead.tags.join(", ") || "-"]]} /></div>}
              </TabsContent>
              {publishedForm.data.definition.sections.filter(section => section.id !== "lead").map(section => { const form = publishedForm.data; return form ? <TabsContent key={section.id} value={section.id} className="lead-detail-subcontent"><LeadSectionEditor lead={lead} published={form} sectionId={section.id} readOnly={!can("leads.edit") || Boolean(lead.archived_at)} onSaved={resource.reload} onDirtyChange={setSectionDirty} onBusyChange={setSectionBusy} /></TabsContent> : null; })}
            </Tabs>}
          </TabsContent>
          <TabsContent value="activity" className="lead-detail-content"><div className="lead-event-list">
            <LeadEvent title="Lead received" date={formatDate(lead.received_at)} />
            {statusHistory.data?.data.length ? [...statusHistory.data.data].reverse().map(entry => <LeadEvent key={entry.id} title={`Status changed: ${entry.from_status} to ${entry.to_status}`} date={formatDate(entry.created_at)} note={entry.note} actor={entry.actor_name} />) : <LeadEvent title={`Status: ${lead.status}`} date={formatDate(lead.status_changed_at)} />}
            <LeadEvent title="Lead updated" date={formatDate(lead.updated_at)} />
            {statusHistory.error && <ErrorNotice error={statusHistory.error} />}
          </div><LeadActivities leadId={lead.id} editable={can("leads.edit") && !lead.archived_at} onDirtyChange={setActivityDirty} onBusyChange={setActivityBusy} /></TabsContent>
          <TabsContent value="follow-up" className="lead-detail-content"><div className="lead-followup-panel">
            <div><span className="field-label">Next follow-up</span><strong>{formatDate(lead.next_follow_up_at)}</strong></div>
            <div><span className="field-label">Tags</span><div className="tag-list">{lead.tags.length ? lead.tags.map(tag => <span className="tag" key={tag}>{tag}</span>) : <span className="muted">No tags</span>}</div></div>
            <FollowUpHistory key={lead.row_version} leadId={lead.id} />
          </div></TabsContent>
          <TabsContent value="enquiry" className="lead-detail-content"><div className="lead-enquiry-panel">
            <ErrorNotice error={enquiries.error} onRetry={enquiries.reload} what="enquiry history" />
            {enquiries.loading ? <Loading /> : enquiries.data?.data.length ? <div className="lead-enquiry-history">
              {[...enquiries.data.data].map(entry => {
                const message = entry.enquiry ? DOMPurify.sanitize(entry.enquiry) : "";
                return <article className="lead-enquiry-entry" key={entry.id}>
                  <header><div><span className="eyebrow">{entry.source_provider || "manual"}</span><h2>{entry.product || "Product not specified"}</h2></div>{entry.reviewed_at ? <Badge>Reviewed</Badge> : <Badge dot className="lead-enquiry-pending">New enquiry</Badge>}</header>
                  <div className="lead-enquiry-message"><span className="field-label">Enquiry details</span>{lead.pii_redacted ? <p className="message">Restricted by contact permission.</p> : message ? <div className="message lead-enquiry-html" dangerouslySetInnerHTML={{ __html: message }} /> : <p className="message">No enquiry details recorded.</p>}</div>
                  <footer><span className="small muted">Received {formatDate(entry.received_at)}</span>{can("leads.edit") && !lead.archived_at && !entry.reviewed_at && <Button type="button" size="sm" variant="outline" onClick={async () => { try { await crm(`/leads/${encodeURIComponent(id)}/enquiries/${encodeURIComponent(entry.id)}/review`, { method: "POST" }); enquiries.reload(); resource.reload(); notify.success("Enquiry marked reviewed."); } catch (failure) { notify.error(errorMessage(failure), { title: "Enquiry could not be reviewed" }); } }}>Mark reviewed</Button>}</footer>
                </article>;
              })}
            </div> : <div className="lead-enquiry-heading"><span className="eyebrow">PRODUCT ENQUIRED</span><h2>{lead.product || "Product not specified"}</h2><p className="muted">No enquiry history recorded.</p></div>}
          </div></TabsContent>
          {isRepeated && <TabsContent value="repeated" className="lead-detail-content"><div className="lead-repeat-panel">
            <RelatedLeads leadId={id} fields={[...relatedFields.values()]} />
          </div></TabsContent>}
        </Tabs>
      </>
    </>}
  </div>;
}

type DetailFieldName = "name" | "company" | "phone" | "email" | "city" | "state" | "address" | "product" | "enquiry" | "tags";

function customFieldText(value: string | number | boolean | string[] | null | undefined) {
  return Array.isArray(value) ? value.join(", ") : String(value ?? "");
}

function savedCustomDetails(lead: Lead, schema: FormSchema): [string, string][] {
  if (lead.pii_redacted) return [];
  const answers = leadAnswers(lead);
  return schema.fields.filter(field => field.source === "custom" && hasAnswer(answers[identity(field)]) && fieldVisible(field, schema, answers)).map(field => {
    const value = answers[identity(field)];
    return [field.label, typeof value === "boolean" ? value ? "Yes" : "No" : customFieldText(value)];
  });
}

function detailDraft(lead: Lead): Record<DetailFieldName, string> {
  return {
    name: lead.name, company: lead.company || "", phone: lead.phone || "", email: lead.email || "",
    city: lead.city || "", state: lead.state || "", address: lead.address || "", product: lead.product || "",
    enquiry: lead.enquiry || "", tags: lead.tags.join(", "),
  };
}

function LeadDetailsEditor({ lead, customFields, onSaved, onDirtyChange, onBusyChange }: { lead: Lead; customFields: LeadCustomField[]; onSaved: () => void; onDirtyChange: (dirty: boolean) => void; onBusyChange: (busy: boolean) => void }) {
  const [draft, setDraft] = useState(() => detailDraft(lead));
  const [custom, setCustom] = useState<Record<string, Answer>>({});
  const [busy, setBusy] = useState(false);
  const previousLead = useRef(lead);
  const notify = useNotify();
  const pii = !lead.pii_redacted;
  const baseline = detailDraft(lead);
  const dirty = (Object.keys(baseline) as DetailFieldName[]).some(key => draft[key] !== baseline[key]) || Object.entries(custom).some(([key, value]) => !equalAnswer(value, lead.custom_fields[key]));
  useEffect(() => { onDirtyChange(dirty); return () => onDirtyChange(false); }, [dirty, onDirtyChange]);
  useEffect(() => { onBusyChange(busy); return () => onBusyChange(false); }, [busy, onBusyChange]);
  useEffect(() => {
    const previous = previousLead.current;
    previousLead.current = lead;
    if (previous.row_version === lead.row_version) return;
    const before = detailDraft(previous);
    const incoming = detailDraft(lead);
    setDraft(current => Object.fromEntries((Object.keys(incoming) as DetailFieldName[]).map(key => [key, current[key] === before[key] ? incoming[key] : current[key]])) as Record<DetailFieldName, string>);
    setCustom(current => Object.fromEntries(Object.entries(current).filter(([key, value]) => JSON.stringify(value ?? null) !== JSON.stringify(lead.custom_fields[key] ?? null))));
  }, [lead]);

  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    try {
      const tags = [...new Set(draft.tags.split(",").map(tag => tag.trim()).filter(Boolean))];
      if (!draft.name.trim()) throw new Error("Enter a lead name.");
      if (tags.length > 20 || tags.some(tag => tag.length > 50)) throw new Error("Use up to 20 tags, each no longer than 50 characters.");
      const customValues: Lead["custom_fields"] = pii ? { ...lead.custom_fields } : {};
      if (pii) for (const field of customFields) {
        if (!(field.field_key in custom)) continue;
        const answer = custom[field.field_key];
        const value = typeof answer === "string" ? answer.trim() : answer;
        if (!hasAnswer(value)) delete customValues[field.field_key];
        else if (field.field_type === "boolean") customValues[field.field_key] = value === true || value === "true";
        else if (field.field_type === "number" || field.field_type === "integer") {
          const number = Number(value);
          if (!Number.isFinite(number)) throw new Error(`${field.label} must be a valid number.`);
          customValues[field.field_key] = number;
        } else if (field.field_type === "multiselect" || field.field_type === "checkboxes") {
          customValues[field.field_key] = Array.isArray(value) ? value : String(value).split(",").map(option => option.trim()).filter(Boolean);
        } else customValues[field.field_key] = value;
      }
      await crm(`/leads/${encodeURIComponent(lead.id)}`, { method: "PUT", body: JSON.stringify({
        name: draft.name.trim(), company: draft.company.trim(), city: draft.city.trim(), state: draft.state.trim(), product: draft.product.trim(),
        phone: pii ? draft.phone.trim() : "", email: pii ? draft.email.trim() || null : null,
        address: pii ? draft.address.trim() : "", enquiry: pii ? draft.enquiry.trim() : "",
        source_provider: lead.source_provider, status_id: lead.status_id, assigned_membership_id: lead.assigned_membership_id,
        team_id: lead.team_id, tags, custom_fields: customValues, next_follow_up_at: lead.next_follow_up_at, row_version: lead.row_version,
      }) });
      notify.success("Lead details saved."); onSaved();
    } catch (error) { notify.error(errorMessage(error), { title: "Lead could not be saved" }); }
    finally { setBusy(false); }
  }

  const standardFields: { name: DetailFieldName; label: string; sensitive?: boolean; multiline?: boolean }[] = [
    { name: "name", label: "Name" }, { name: "company", label: "Company" }, { name: "phone", label: "Phone", sensitive: true },
    { name: "email", label: "Email", sensitive: true }, { name: "city", label: "City" }, { name: "state", label: "State" },
    { name: "address", label: "Address", sensitive: true, multiline: true }, { name: "product", label: "Product / service" },
    { name: "enquiry", label: "Enquiry", sensitive: true, multiline: true }, { name: "tags", label: "Tags" },
  ];
  const visible = standardFields.filter(field => pii || !field.sensitive);
  const contactNames: DetailFieldName[] = ["name", "company", "phone", "email", "city", "state", "address"];
  const standardRow = (field: typeof standardFields[number]) => <tr key={field.name}><th scope="row">{field.label}</th><td className="lead-attribute-editable">
    {field.multiline ? <textarea className="lead-attribute-input" rows={3} aria-label={field.label} value={draft[field.name]} disabled={busy} onChange={event => setDraft(current => ({ ...current, [field.name]: event.target.value }))} /> :
      <input className="lead-attribute-input" aria-label={field.label} type={field.name === "email" ? "email" : field.name === "phone" ? "tel" : "text"} value={draft[field.name]} disabled={busy} required={field.name === "name"} onChange={event => setDraft(current => ({ ...current, [field.name]: event.target.value }))} />}
  </td></tr>;
  const customRow = (field: LeadCustomField) => {
    const value = field.field_key in custom ? custom[field.field_key] : lead.custom_fields[field.field_key] ?? null;
    const update = (answer: Answer) => setCustom(current => ({ ...current, [field.field_key]: answer }));
    const choiceField = { source: "custom" as const, key: field.field_key, label: field.label, field_type: field.field_type, options: field.options, required: false, help_text: "", width: "half" as const, minimum: null, maximum: null, max_length: 1000, visible_when: null };
    const choiceMode = field.field_type === "radio" ? "radio" : field.field_type === "checkboxes" || field.field_type === "multiselect" ? "checkbox" : null;
    return <tr key={field.field_key}><th scope="row">{field.label}</th><td className="lead-attribute-editable">{choiceMode ? <ChoiceControl field={choiceField} label={field.label} options={field.options} value={value} onChange={update} disabled={busy} mode={choiceMode} /> : field.field_type === "boolean" || field.field_type === "select" ? <select className="lead-attribute-input" aria-label={field.label} value={customFieldText(value)} disabled={busy} onChange={event => update(event.target.value)}><option value="">Not provided</option>{field.field_type === "boolean" ? <><option value="true">Yes</option><option value="false">No</option></> : field.options.map(option => <option key={option} value={option}>{option}</option>)}</select> : <input className="lead-attribute-input" aria-label={field.label} type={field.field_type === "number" ? "number" : "text"} value={customFieldText(value)} disabled={busy} onChange={event => update(event.target.value)} />}</td></tr>;
  };

  return <form className="lead-details-editor" onSubmit={save}><div className="lead-details-editor-toolbar"><h2>Lead details</h2><Button type="submit" size="sm" disabled={busy}>{busy ? "Saving..." : "Save section"}</Button></div><div className="lead-attribute-columns">
    <LeadAttributeTable title="Contact details" items={[]}><>{visible.filter(field => contactNames.includes(field.name)).map(standardRow)}</></LeadAttributeTable>
    <LeadAttributeTable title="Lead details" items={[]}><>{visible.filter(field => !contactNames.includes(field.name)).map(standardRow)}{pii && customFields.map(customRow)}{[["Status", lead.status], ["Lead owner", lead.assignee || "Unassigned"], ["Team", lead.team_name || "-"], ["Next follow-up", formatDate(lead.next_follow_up_at)], ["Source", lead.source_account_name || lead.source_provider], ["Received", formatDate(lead.received_at)], ["Last updated", formatDate(lead.updated_at)]].map(([label, value]) => <tr key={label}><th scope="row">{label}</th><td>{value}</td></tr>)}</></LeadAttributeTable>
  </div></form>;
}

function LeadAttributeTable({ title, items, emptyMessage = "No details available.", children }: { title: string; items: [string, string][]; emptyMessage?: string; children?: React.ReactNode }) {
  return <div className="lead-attribute-table-wrap" role="region" aria-label={title} tabIndex={0}>
    <table className="lead-attribute-table">
      <thead>
        <tr><th className="lead-attribute-title" colSpan={2}>{title}</th></tr>
        <tr className="lead-attribute-columns-head"><th scope="col">Parameter</th><th scope="col">Value</th></tr>
      </thead>
      <tbody>{children ? children : items.length ? items.map(([label, value]) => <tr key={label}><th scope="row">{label}</th><td>{value}</td></tr>) : <tr><td className="lead-attribute-empty" colSpan={2}>{emptyMessage}</td></tr>}</tbody>
    </table>
  </div>;
}

function LeadEvent({ title, date, note, actor }: { title: string; date: string; note?: string | null; actor?: string }) {
  return <div className="lead-event"><span className="lead-event-marker" /><div><strong>{title}</strong><time>{date}</time>{actor && <span className="small muted">By {actor}</span>}{note !== undefined && <p className="lead-event-note">{note || "Note restricted by contact permission."}</p>}</div></div>;
}
