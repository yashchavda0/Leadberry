"use client";

import Link from "next/link";
import { FIELD_TYPES, identity, type FieldChange, type FieldChangePreview, type FormSchema, type OptionMappings } from "@/lib/lead-form";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";

const BLANK = "__blank";
const show = (value: unknown) => typeof value === "string" ? value : JSON.stringify(value);

function ChangeCard({ change, replacements, mapping, onMap }: { change: FieldChange; replacements: string[]; mapping: Record<string, string | null>; onMap: (option: string, value: string | null | undefined) => void }) {
  const unmapped = change.removed_options.some(item => mapping[item.option] === undefined);
  return <section className="field-change">
    <header><strong>{change.label}</strong><Badge variant="outline">{FIELD_TYPES[change.old_type]} to {FIELD_TYPES[change.new_type]}</Badge></header>
    <p className="small muted">{change.with_values} lead{change.with_values === 1 ? "" : "s"} have a value; {change.with_values - change.failing_count} convert automatically.</p>
    {change.removed_options.length > 0 && <div className="field-change-options">
      <span className="small">These options no longer exist. Choose what leads using them should get.</span>
      {change.removed_options.map(item => <label className="field-change-option" key={item.option}>
        <span>{item.option} <small className="muted">({item.count})</small></span>
        <select className="select" aria-label={`Replacement for ${item.option}`} value={mapping[item.option] === undefined ? "" : mapping[item.option] === null ? BLANK : mapping[item.option] ?? ""} onChange={event => onMap(item.option, event.target.value === "" ? undefined : event.target.value === BLANK ? null : event.target.value)}>
          <option value="">Choose replacement</option><option value={BLANK}>Leave blank</option>{replacements.map(option => <option key={option} value={option}>{option}</option>)}
        </select>
      </label>)}
    </div>}
    {change.failing_count > 0 && !unmapped && <div className="field-change-failing" role="alert">
      <span className="small">{change.failing_count} value{change.failing_count === 1 ? "" : "s"} cannot be converted. Edit these leads, then check again.</span>
      <ul>{change.failing.map(item => <li key={item.lead_id}><Link href={`/leads/${item.lead_id}`} target="_blank">{item.lead_name}</Link><code>{show(item.value)}</code></li>)}</ul>
      {change.failing_count > change.failing.length && <span className="small muted">Showing the first {change.failing.length}.</span>}
    </div>}
  </section>;
}

export default function FieldChangesDialog({ review, schema, mappings, busy, onRemap, onConfirm, onCancel }: {
  review: FieldChangePreview; schema: FormSchema; mappings: OptionMappings; busy: boolean; onRemap: (mappings: OptionMappings) => void; onConfirm: () => void; onCancel: () => void;
}) {
  const unresolved = review.changes.some(change => change.failing_count > 0);
  const replacementsFor = (key: string) => schema.fields.find(item => identity(item) === `custom:${key}`)?.options ?? [];
  function map(key: string, option: string, value: string | null | undefined) {
    const next = { ...(mappings[key] ?? {}) };
    if (value === undefined) delete next[option]; else next[option] = value;
    onRemap({ ...mappings, [key]: next });
  }
  return <Dialog open onOpenChange={open => { if (!open && !busy) onCancel(); }}>
    <DialogContent size="lg">
      <DialogHeader>
        <DialogTitle>Review field changes</DialogTitle>
        <DialogDescription>Existing lead values are converted when you publish. Nothing changes until every value can be converted.</DialogDescription>
      </DialogHeader>
      <div className="field-changes">
        {review.changes.map(change => <ChangeCard key={change.field_key} change={change} replacements={replacementsFor(change.field_key)} mapping={mappings[change.field_key] ?? {}} onMap={(option, value) => map(change.field_key, option, value)} />)}
        {review.retiring.length > 0 && <section className="field-change">
          <header><strong>Retired fields</strong></header>
          <p className="small muted">{review.retiring.map(item => item.label).join(", ")} will be hidden from forms, tables, and exports. Stored values stay on the leads.</p>
        </section>}
      </div>
      <DialogFooter>
        <Button variant="outline" disabled={busy} onClick={onCancel}>Cancel</Button>
        {unresolved && <Button variant="outline" disabled={busy} onClick={() => onRemap(mappings)}>Check again</Button>}
        <Button disabled={busy || unresolved} onClick={onConfirm}>{busy ? "Please wait..." : "Convert and publish"}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>;
}
