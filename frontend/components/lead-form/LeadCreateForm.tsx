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
  const [existingLead, setExistingLead] = useState<{ id: string; name: string } | null>(null);
  const root = useRef<HTMLFormElement>(null);
  const selectionVersion = useRef(0);
  const initializedCopy = useRef(false);
  const notify = useNotify();
  const router = useRouter();
  const copyFrom = useSearchParams().get("copy_from");
  const pii = can("leads.pii.view");
  const selectedStatusId = statusId || options.data?.statuses.find(status => status.is_default)?.id || "";
  const required = options.data?.statuses.find(status => status.id === selectedStatusId)?.required_fields || [];
  const schema = published.data?.definition;
  const section = schema?.sections.find(item => item.id === sectionId) || schema?.sections[0];
  const sectionIndex = schema?.sections.findIndex(item => item.id === section?.id) ?? 0;
  const dirty = Object.values(values).some(hasAnswer);
  useEffect(() => {
    const handler = (event: BeforeUnloadEvent) => { if (dirty) event.preventDefault(); };
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, [dirty]);

  async function selectExistingLead(id: string) {
    if (dirty && !window.confirm("Discard the current form answers?")) return;
    const version = ++selectionVersion.current;
    if (!id) { setBusy(false); setExistingLead(null); setValues({}); setTeam(""); setSectionId("lead"); return; }
    setBusy(true);
    try {
      const lead = await crm<Lead>(`/leads/${encodeURIComponent(id)}`);
      const form = await crm<PublishedForm>(lead.team_id ? `/lead-form?team_id=${encodeURIComponent(lead.team_id)}` : "/lead-form");
      if (version !== selectionVersion.current) return;
      const allowed = new Set(form.definition.fields.map(field => `${field.source}:${field.key}`));
      const answers = leadAnswers(lead);
      if (Object.entries(answers).some(([key, value]) => !allowed.has(key) && hasAnswer(value))) notify.warning("Some saved values are not in the current form and could not be copied.");
      setValues(Object.fromEntries(Object.entries(answers).filter(([key]) => allowed.has(key))));
      setTeam(lead.team_id || ""); setSectionId("lead"); setExistingLead({ id: lead.id, name: lead.name });
    } catch (failure) { if (version === selectionVersion.current) notify.error(errorMessage(failure), { title: "Lead could not be loaded" }); }
    finally { if (version === selectionVersion.current) setBusy(false); }
  }

  useEffect(() => {
    if (copyFrom && !initializedCopy.current) {
      initializedCopy.current = true;
      void selectExistingLead(copyFrom);
    }
  }, [copyFrom]);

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
        ...(existingLead ? { copy_from_lead_id: existingLead.id } : {}),
      }) });
      if (result.needs_review) notify.warning("Enquiry queued for review.");
      else if (result.returning) notify.success("Returning lead: new enquiry recorded.");
      else notify.success("Lead created.");
      if (another) { setValues({}); setExistingLead(null); setSectionId("lead"); setStatusId(""); setTeam(""); setSource("manual"); setFollowUp(""); setAssignee(identity?.membership_id || ""); }
      else { setValues({}); router.push(`/leads/${result.id}`); }
    } catch (failure) { notify.error(errorMessage(failure), { title: "Lead could not be created" }); }
    finally { setBusy(false); }
  }
  if (published.loading || options.loading) return <Loading />;
  if (published.error || options.error) return <ErrorNotice error={published.error || options.error} onRetry={() => { published.reload(); options.reload(); }} what="lead form" />;
  if (!schema || !section) return null;
  return <form ref={root} onSubmit={save} className="lead-create-schema" noValidate>
    <LeadAssignmentPicker path="/leads" label="Copy from existing lead" value={existingLead?.id || ""} initialLabel={existingLead?.name} emptyLabel="Start with a blank lead" requireActiveStatus={false} showLeadDetails onChange={id => void selectExistingLead(id)} />
    <nav className="schema-section-nav" aria-label="Lead form sections">{schema.sections.map(item => {
      const fields = item.fields.filter(key => { const field = schema.fields.find(field => `${field.source}:${field.key}` === key); return field && visible(field, schema, values); });
      return <button type="button" key={item.id} aria-current={section.id === item.id ? "step" : undefined} onClick={() => setSectionId(item.id)}>{item.label}<small>{fields.filter(key => hasAnswer(values[key])).length}/{fields.length}</small></button>;
    })}</nav>
    <section className="lead-schema-editor"><header className="schema-section-header"><h2>{section.label}</h2><span className="small muted">{sectionIndex + 1} of {schema.sections.length}</span></header><SectionFields schema={schema} sectionId={section.id} values={values} onChange={setValues} pii={pii} disabled={busy} statusRequired={required} /></section>
    <div className="schema-step-actions"><Button type="button" variant="outline" disabled={sectionIndex === 0 || busy} onClick={() => setSectionId(schema.sections[sectionIndex - 1].id)}><ChevronLeft size={16} />Previous</Button>{sectionIndex < schema.sections.length - 1 && <Button type="button" variant="outline" disabled={busy} onClick={() => setSectionId(schema.sections[sectionIndex + 1].id)}>Next<ChevronRight size={16} /></Button>}</div>
    <details className="schema-workflow" open={required.includes("next_follow_up_at") || undefined}><summary>Status &amp; ownership</summary><div className="form-grid">
      <Field label="Status"><select className="select" aria-label="Status" value={selectedStatusId} disabled={busy} onChange={event => setStatusId(event.target.value)}>{options.data?.statuses.map(status => <option key={status.id} value={status.id}>{status.name}</option>)}</select></Field>
      <Field label="Next follow-up"><input className="input" type="datetime-local" value={followUp} disabled={busy} onChange={event => setFollowUp(event.target.value)} required={required.includes("next_follow_up_at")} /></Field>
      <Field label="Source"><input className="input" value={source} pattern="(?:[a-z0-9_]|-){1,100}" maxLength={100} disabled={busy} onChange={event => setSource(event.target.value)} /></Field>
      {can("leads.assign") && <LeadAssignmentPicker path="/leads/assignees" label="Assigned user" value={assignee} initialLabel={assignee === identity?.membership_id ? "Me" : undefined} onChange={setAssignee} />}
      {can("leads.view") && <LeadAssignmentPicker path={can("leads.assign") ? "/teams" : "/teams/mine"} label="Assigned team" value={team} emptyLabel="No team" onChange={setTeam} />}
    </div></details>
    <footer className="form-actions"><Button type="button" variant="outline" disabled={busy} onClick={() => { if (!dirty || window.confirm("Discard this unsaved lead?")) router.push("/leads"); }}>Cancel</Button><Button type="submit" value="another" variant="outline" disabled={busy}>Create &amp; add another</Button><Button type="submit" disabled={busy}><Check size={16} />{busy ? "Saving..." : "Create lead"}</Button></footer>
  </form>;
}