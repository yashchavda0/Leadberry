"use client";

import { useState } from "react";
import LeadAssignmentPicker from "@/components/LeadAssignmentPicker";
import Icon from "@/components/Icon";
import { Badge } from "@/components/ui/badge";
import { useNotify } from "@/components/Notifications";
import { ErrorNotice, Loading } from "@/components/Ui";
import { Button } from "@/components/ui/button";
import { crm, errorMessage } from "@/lib/crm";
import { useResource } from "@/lib/hooks";

type Source = "website" | "indiamart" | "tradeindia";
type Rule = { source: Source; team_id: string; team_name: string; team_active: boolean; enabled: boolean };
type Preview = { reason: "no_rule" | "team_inactive" | "no_eligible_member" | "assigned"; member_name?: string };
const sources: { id: Source; name: string; detail: string }[] = [
  { id: "website", name: "Website API", detail: "Server-side form submissions" },
  { id: "indiamart", name: "IndiaMART", detail: "Marketplace enquiries" },
  { id: "tradeindia", name: "TradeIndia", detail: "Marketplace enquiries" },
];

export default function AssignmentRules() {
  const rules = useResource<{ data: Rule[] }>("/assignment-rules");
  return <section className="intake-section">
    <div className="intake-section-header">
      <div><h2>Assignment rules</h2><p className="small muted">Route new leads by source using one active team.</p></div>
    </div>
    <ErrorNotice error={rules.error} />
    {rules.loading ? <Loading /> : <div className="routing-grid">{sources.map(source => {
      const rule = rules.data?.data.find(item => item.source === source.id);
      return <SourceRule key={`${source.id}-${rule?.team_id || "none"}-${rule?.enabled}`} source={source} rule={rule} onSaved={rules.reload} />;
    })}</div>}
  </section>;
}

function SourceRule({ source, rule, onSaved }: { source: { id: Source; name: string; detail: string }; rule?: Rule; onSaved: () => void }) {
  const notify = useNotify();
  const [team, setTeam] = useState(rule?.team_id || "");
  const [enabled, setEnabled] = useState(rule?.enabled ?? true);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false);
  async function save() {
    setBusy(true);
    try { await crm(`/assignment-rules/${source.id}`, { method: "PUT", body: JSON.stringify({ team_id: team, enabled }) }); setPreview(null); onSaved(); notify.success(`${source.name} assignment saved.`); }
    catch (error) { notify.error(errorMessage(error), { title: "Assignment rule could not be saved" }); }
    finally { setBusy(false); }
  }
  async function inspect() {
    setBusy(true);
    try { setPreview(await crm<Preview>(`/assignment-rules/${source.id}/preview`)); }
    catch (error) { notify.error(errorMessage(error), { title: "Preview unavailable" }); }
    finally { setBusy(false); }
  }
  const status = !enabled ? "Disabled" : preview?.reason === "assigned" ? "Ready" : rule?.team_active ? "Configured" : "Team inactive";
  const statusVariant = status === "Ready" || status === "Configured" ? "success" : status === "Disabled" ? "outline" : "warning";
  const previewText = preview?.reason === "assigned" ? `Next assignee: ${preview.member_name}` : preview?.reason === "team_inactive" ? "Team inactive. New leads remain unassigned." : preview?.reason === "no_eligible_member" ? "No eligible team member. New leads remain unassigned." : preview ? "No active rule. New leads remain unassigned." : "";
  return <article className="routing-row">
    <div className="routing-row-heading">
      <div className="routing-source-icon" aria-hidden="true"><Icon name={source.id === "website" ? "plug" : source.id === "indiamart" ? "store" : "building"} size={18} /></div>
      <div className="routing-source-copy"><h3>{source.name}</h3><span className="small muted">{source.detail}</span></div>
      <Badge variant={statusVariant} dot>{status}</Badge>
    </div>
    <div className="routing-fields">
      <LeadAssignmentPicker path="/assignment-rules/teams" label="Assignment team" value={team} initialLabel={rule?.team_name} emptyLabel="Choose team" onChange={setTeam} />
      <label className="routing-enabled"><span>Routing</span><span className="routing-switch"><input type="checkbox" checked={enabled} onChange={event => setEnabled(event.target.checked)} /><span aria-hidden="true" /></span><strong>{enabled ? "Enabled" : "Disabled"}</strong></label>
    </div>
    {preview && <div className="routing-preview" role="status"><Icon name={preview.reason === "assigned" ? "check" : "info"} size={14} /><span>{previewText}</span></div>}
    {!preview && <div className="routing-preview routing-fallback"><Icon name="leads" size={14} /><span>{enabled ? "Fallback: unassigned when no team member is eligible" : "Routing disabled; new leads stay unassigned"}</span></div>}
    <div className="routing-actions">
      <Button variant="outline" size="sm" disabled={!rule || busy} onClick={() => void inspect()}><Icon name="history" />Preview</Button>
      <Button size="sm" disabled={!team || busy} onClick={() => void save()}>{busy ? "Saving..." : "Save rule"}</Button>
    </div>
  </article>;
}