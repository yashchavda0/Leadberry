"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Check, ChevronLeft, ChevronRight } from "lucide-react";
import { crm, errorMessage, type Lead, type Status } from "@/lib/crm";
import { type Answers, type PublishedForm, answerPayload, hasAnswer, leadAnswers, validateForm, visible } from "@/lib/lead-form";
import { useResource } from "@/lib/hooks";
import { useSession } from "@/components/Session";
import { useNotify } from "@/components/Notifications";
import { ErrorNotice, Field, Loading } from "@/components/Ui";
import LeadAssignmentPicker from "@/components/LeadAssignmentPicker";
import { Button } from "@/components/ui/button";
import SectionFields from "./SectionFields";

export default function LeadCreateForm() {
  const { can, identity } = useSession();
  const searchParams = useSearchParams();
  const copyFrom = searchParams.get("copy_from");
  const sourceLead = useResource<Lead>(copyFrom ? `/leads/${encodeURIComponent(copyFrom)}` : null);
  const sourceForm = useResource<PublishedForm>(sourceLead.data ? sourceLead.data.team_id ? `/lead-form?team_id=${encodeURIComponent(sourceLead.data.team_id)}` : "/lead-form" : null);
  const [team, setTeam] = useState("");
  const published = useResource<PublishedForm>(team ? `/lead-form?team_id=${team}` : "/lead-form");
  const options = useResource<{ statuses: (Status & { required_fields?: string[]; is_default?: boolean })[] }>("/leads/options");
  const [values, setValues] = useState<Answers>({});
  const [sectionId, setSectionId] = useState("lead");
  const [statusId, setStatusId] = useState("");
  const [assignee, setAssignee] = useState(identity?.membership_id || "");
  const [source, setSource] = useState("manual");
  const [followUp, setFollowUp] = useState("");
  const [busy, setBusy] = useState(false);
  const [prefilledLeadId, setPrefilledLeadId] = useState("");
  const root = useRef<HTMLFormElement>(null);
  const notify = useNotify();
  const router = useRouter();
  const pii = can("leads.pii.view");
  const selectedStatusId = statusId || options.data?.statuses.find(status => status.is_default)?.id || "";
  const required = options.data?.statuses.find(status => status.id === selectedStatusId)?.required_fields || [];
  const schema = published.data?.definition;
  const section = schema?.sections.find(item => item.id === sectionId) || schema?.sections[0];
  const sectionIndex = schema?.sections.findIndex(item => item.id === section?.id) ?? 0;
  const dirty = Object.values(values).some(hasAnswer) || Boolean(team || statusId || followUp || source !== "manual" || assignee !== (identity?.membership_id || ""));
  const goBack = () => { if (!dirty || window.confirm("Discard this unsaved lead?")) router.push(copyFrom ? `/leads/${encodeURIComponent(copyFrom)}` : "/leads"); };
  useEffect(() => {
    const handler = (event: BeforeUnloadEvent) => { if (dirty) event.preventDefault(); };
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, [dirty]);

  useEffect(() => {
    if (!copyFrom || !sourceLead.data || !sourceForm.data || prefilledLeadId === copyFrom) return;
    const sourceTeam = sourceLead.data.team_id || "";
    if (team !== sourceTeam) {
      setTeam(sourceTeam);
      return;
    }
    const allowed = new Set(sourceForm.data.definition.fields.map(field => `${field.source}:${field.key}`));
    setValues(Object.fromEntries(Object.entries(leadAnswers(sourceLead.data)).filter(([key]) => allowed.has(key))));
    setPrefilledLeadId(copyFrom);
    setSectionId("lead");
  }, [copyFrom, sourceLead.data, sourceForm.data, prefilledLeadId, team]);

  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!schema || !published.data) return;
    const problem = validateForm(schema, values, pii, undefined, required);
    if (problem) {
      setSectionId(problem.section); notify.error(problem.message);
      requestAnimationFrame(() => root.current?.querySelector<HTMLElement>(`[data-field-key="${problem.field}"] input, [data-field-key="${problem.field}"] select, [data-field-key="${problem.field}"] textarea`)?.focus());
      return;
    }
    if (required.includes("next_follow_up_at") && !followUp) { notify.error("A next follow-up time is required for this status."); return; }
    setBusy(true);
    try {
      const another = (event.nativeEvent as SubmitEvent).submitter?.getAttribute("value") === "another";
      const payload = answerPayload(values, pii);
      const result = await crm<{ id: string; created: boolean; returning?: boolean; needs_review?: boolean }>("/leads", { method: "POST", headers: { "X-Lead-Form-Revision": String(published.data.revision) }, body: JSON.stringify({
        ...payload, status_id: selectedStatusId || null,
        assigned_membership_id: can("leads.assign") ? assignee || null : identity?.membership_id || null,
        team_id: team || null, source_provider: source,
        next_follow_up_at: followUp ? new Date(followUp).toISOString() : null,
        ...(copyFrom ? { copy_from_lead_id: copyFrom } : {}),
      }) });
      if (result.needs_review) notify.warning("Enquiry queued for review.");
      else if (result.returning) notify.success("Returning lead: new enquiry recorded.");
      else notify.success("Lead created.");
      if (another) { setValues({}); setPrefilledLeadId(copyFrom || ""); setSectionId("lead"); setStatusId(""); setTeam(""); setSource("manual"); setFollowUp(""); setAssignee(identity?.membership_id || ""); }
      else { setValues({}); router.push(`/leads/${result.id}`); }
    } catch (failure) { notify.error(errorMessage(failure), { title: "Lead could not be created" }); }
    finally { setBusy(false); }
  }
  const header = <div className="page-header lead-create-header"><Button type="button" variant="outline" className="lead-create-back" aria-label="Back to leads" title="Back to leads" disabled={busy} onClick={goBack}><ChevronLeft size={18} /></Button><h1>{copyFrom ? "Copy lead" : "New lead"}</h1></div>;
  if (published.loading || options.loading || sourceLead.loading || sourceForm.loading) return <>{header}<Loading /></>;
  if (published.error || options.error || sourceLead.error || sourceForm.error) return <>{header}<ErrorNotice error={published.error || options.error || sourceLead.error || sourceForm.error} onRetry={() => { published.reload(); options.reload(); sourceLead.reload(); sourceForm.reload(); }} what={copyFrom ? "source lead" : "lead form"} /></>;
  if (!schema || !section) return header;
  return <>{header}<form ref={root} onSubmit={save} className="lead-create-schema" noValidate>
    <nav className="schema-section-nav" aria-label="Lead form sections">{schema.sections.map(item => {
      const fields = item.fields.filter(key => { const field = schema.fields.find(field => `${field.source}:${field.key}` === key); return field && visible(field, schema, values); });
      return <button type="button" key={item.id} aria-current={section.id === item.id ? "step" : undefined} onClick={() => setSectionId(item.id)}>{item.label}<small>{fields.filter(key => hasAnswer(values[key])).length}/{fields.length}</small></button>;
    })}</nav>
    <section className="lead-schema-editor"><header className="schema-section-header"><h2>{section.label}</h2><span className="small muted">{sectionIndex + 1} of {schema.sections.length}</span></header><SectionFields schema={schema} sectionId={section.id} values={values} onChange={setValues} pii={pii} disabled={busy} statusRequired={required} /></section>
    <div className="schema-step-actions"><Button type="button" variant="outline" disabled={sectionIndex === 0 || busy} onClick={() => setSectionId(schema.sections[sectionIndex - 1].id)}><ChevronLeft size={16} />Previous</Button>{sectionIndex < schema.sections.length - 1 && <Button type="button" variant="outline" disabled={busy} onClick={() => setSectionId(schema.sections[sectionIndex + 1].id)}>Next<ChevronRight size={16} /></Button>}</div>
    <section className="schema-workflow" aria-labelledby="lead-workflow-heading">
      <h2 id="lead-workflow-heading">Status &amp; ownership</h2>
      <div className="form-grid schema-workflow-ownership">
        <Field label="Status"><select className="select" aria-label="Status" value={selectedStatusId} disabled={busy} onChange={event => setStatusId(event.target.value)}>{options.data?.statuses.map(status => <option key={status.id} value={status.id}>{status.name}</option>)}</select></Field>
        {can("leads.assign") && <LeadAssignmentPicker path="/leads/assignees" label="Assigned user" value={assignee} initialLabel={assignee === identity?.membership_id ? "Me" : undefined} onChange={setAssignee} />}
        {can("leads.view") && <LeadAssignmentPicker path={can("leads.assign") ? "/teams" : "/teams/mine"} label="Assigned team" value={team} emptyLabel="No team" onChange={setTeam} />}
      </div>
      <div className="schema-workflow-more"><div className="form-grid">
        <Field label="Next follow-up"><input className="input" type="datetime-local" value={followUp} disabled={busy} onChange={event => setFollowUp(event.target.value)} required={required.includes("next_follow_up_at")} /></Field>
        <Field label="Source"><input className="input" value={source} pattern="(?:[a-z0-9_]|-){1,100}" maxLength={100} disabled={busy} onChange={event => setSource(event.target.value)} /></Field>
      </div></div>
    </section>
    <footer className="form-actions"><Button type="button" variant="outline" disabled={busy} onClick={goBack}>Cancel</Button><Button type="submit" value="another" variant="outline" disabled={busy}>Create &amp; add another</Button><Button type="submit" disabled={busy}><Check size={16} />{busy ? "Saving..." : "Create lead"}</Button></footer>
  </form></>;
}