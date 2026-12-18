"use client";

import { useEffect, useRef, useState } from "react";
import { LayoutGrid, Table2 } from "lucide-react";
import { crm, errorMessage, type Lead } from "@/lib/crm";
import { type Answers, type PublishedForm, answerPayload, equalAnswer, leadAnswers, validateForm } from "@/lib/lead-form";
import { useNotify } from "@/components/Notifications";
import { Button } from "@/components/ui/button";
import { Tip } from "@/components/ui/tip";
import SectionFields from "./SectionFields";

export default function LeadSectionEditor({ lead, published, sectionId, readOnly, onSaved, onDirtyChange, onBusyChange }: { lead: Lead; published: PublishedForm; sectionId: string; readOnly: boolean; onSaved: () => void; onDirtyChange?: (dirty: boolean) => void; onBusyChange?: (busy: boolean) => void }) {
  const [state, setState] = useState(() => ({ baseline: leadAnswers(lead), draft: leadAnswers(lead), version: lead.row_version }));
  const [layout, setLayout] = useState<"detail" | "form">("form");
  const [busy, setBusy] = useState(false);
  const root = useRef<HTMLFormElement>(null);
  const notify = useNotify();
  const section = published.definition.sections.find(item => item.id === sectionId) || published.definition.sections[0];
  const dirty = Object.keys(state.draft).some(key => !equalAnswer(state.draft[key], state.baseline[key]));
  const sectionDirty = section.fields.some(key => !equalAnswer(state.draft[key], state.baseline[key]));
  useEffect(() => { onDirtyChange?.(dirty); return () => onDirtyChange?.(false); }, [dirty, onDirtyChange]);
  useEffect(() => { onBusyChange?.(busy); return () => onBusyChange?.(false); }, [busy, onBusyChange]);
  useEffect(() => {
    setState(current => {
      if (current.version === lead.row_version) return current;
      const incoming = leadAnswers(lead);
      const draft = { ...incoming };
      for (const [key, value] of Object.entries(current.draft)) if (!equalAnswer(value, current.baseline[key])) draft[key] = value;
      return { baseline: incoming, draft, version: lead.row_version };
    });
  }, [lead]);
  useEffect(() => {
    const handler = (event: BeforeUnloadEvent) => { if (dirty) event.preventDefault(); };
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, [dirty]);

  async function save(event: React.FormEvent) {
    event.preventDefault();
    const problem = validateForm(published.definition, state.draft, !lead.pii_redacted, section.id);
    if (problem) { notify.error(problem.message); return; }
    const next: Answers = { ...state.baseline };
    for (const key of section.fields) next[key] = state.draft[key] ?? null;
    setBusy(true);
    try {
      const result = await crm<{ row_version: number }>(`/leads/${encodeURIComponent(lead.id)}`, {
        method: "PUT", headers: { "X-Lead-Form-Revision": String(published.revision) },
        body: JSON.stringify({ ...answerPayload(next, !lead.pii_redacted, lead),
          source_provider: lead.source_provider, status_id: lead.status_id, assigned_membership_id: lead.assigned_membership_id,
          team_id: lead.team_id, next_follow_up_at: lead.next_follow_up_at, row_version: state.version }),
      });
      setState(current => ({ ...current, baseline: next, version: result.row_version }));
      notify.success(`${section.label} saved.`); onSaved();
    } catch (failure) { notify.error(errorMessage(failure), { title: "Section could not be saved" }); }
    finally { setBusy(false); }
  }
  return <form ref={root} onSubmit={save} className={`lead-schema-editor${layout === "detail" ? " lead-section-details" : ""}`}>
    <header className="schema-section-header"><h2>{section.label}</h2><div className="actions"><div className="lead-detail-view-switch" role="group" aria-label={`${section.label} view`}><Tip label="Table view"><button type="button" aria-label="Table view" aria-pressed={layout === "detail"} onClick={() => setLayout("detail")}><Table2 size={16} aria-hidden="true" /></button></Tip><Tip label="Form view"><button type="button" aria-label="Form view" aria-pressed={layout === "form"} onClick={() => setLayout("form")}><LayoutGrid size={16} aria-hidden="true" /></button></Tip></div>{!readOnly && <><span className="small muted" role="status">{sectionDirty ? "Unsaved changes" : ""}</span><Button type="submit" size="sm" disabled={busy || !sectionDirty}>{busy ? "Saving..." : "Save section"}</Button></>}</div></header>
    <div className={layout === "detail" ? "lead-section-fields" : "lead-form-view-fields"} role="region" aria-label={`${section.label} fields`} tabIndex={0}><SectionFields schema={published.definition} sectionId={section.id} values={state.draft} onChange={draft => setState(current => ({ ...current, draft }))} pii={!lead.pii_redacted} disabled={busy} readOnly={readOnly} detailLayout={layout === "detail"} /></div>
  </form>;
}