"use client";

import { useState } from "react";
import { duplicateLabelFields, FIELD_TYPES, identity, isPinned, type Condition, type FieldType, type FormField, type FormSchema } from "@/lib/lead-form";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/Ui";

export type EditTarget = { key: string | null; sectionId: string; field: FormField };

const CHOICE_TYPES: FieldType[] = ["select", "radio", "multiselect", "checkboxes"];
const NUMBER_TYPES: FieldType[] = ["number", "integer"];

export default function FieldDialog({ target, schema, disabled, onCancel, onSave }: {
  target: EditTarget; schema: FormSchema; disabled: boolean; onCancel: () => void; onSave: (field: FormField, sectionId: string) => void;
}) {
  const [draft, setDraft] = useState<FormField>(target.field);
  const [sectionId, setSectionId] = useState(target.sectionId);
  const custom = draft.source === "custom";
  const pinned = isPinned(identity(draft));
  const nameField = draft.source === "builtin" && draft.key === "name";
  const choices = CHOICE_TYPES.includes(draft.field_type);
  const numeric = NUMBER_TYPES.includes(draft.field_type);
  const condition = draft.visible_when;
  const dependency = condition ? schema.fields.find(item => identity(item) === condition.field) : undefined;
  const dependencyNumeric = dependency ? NUMBER_TYPES.includes(dependency.field_type) : false;
  const previewFields = schema.fields.map(item => identity(item) === identity(draft) ? draft : item);
  const duplicateName = duplicateLabelFields(previewFields).length > 0;
  const canSave = !disabled && draft.label.trim().length > 0 && !duplicateName && draft.options.length <= 1000 && (!choices || draft.options.some(option => option.trim()));

  function changeType(type: FieldType) {
    setDraft({ ...draft, field_type: type, options: CHOICE_TYPES.includes(type) ? (draft.options.length ? draft.options : ["Option 1", "Option 2"]) : [] });
  }
  function save() {
    onSave({ ...draft, label: draft.label.trim(), help_text: draft.help_text.trim(), options: choices ? draft.options.map(option => option.trim()).filter(Boolean) : [] }, sectionId);
  }

  return <Dialog open onOpenChange={open => { if (!open) onCancel(); }}>
    <DialogContent size="lg">
      <DialogHeader>
        <DialogTitle>{target.key === null ? "Add field" : "Edit field"}</DialogTitle>
        <DialogDescription>{custom ? "Custom fields appear on every lead record." : "Standard fields keep their built-in behaviour. You can change the label, section, and width."}</DialogDescription>
      </DialogHeader>
      <fieldset className="fb-form" disabled={disabled}>
        <div className="fb-form-grid">
          <Field label="Field name"><input className="input" value={draft.label} maxLength={100} placeholder="e.g. Budget" aria-invalid={duplicateName} onChange={event => setDraft({ ...draft, label: event.target.value })} />{duplicateName && <span className="hint" role="alert">This field name is already in use. Choose a unique name.</span>}</Field>
          <Field label="Field type"><select className="select" value={draft.field_type} disabled={!custom} onChange={event => changeType(event.target.value as FieldType)}>{Object.entries(FIELD_TYPES).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></Field>
          <Field label="Section"><select className="select" value={sectionId} disabled={pinned} onChange={event => setSectionId(event.target.value)}>{schema.sections.map(section => <option key={section.id} value={section.id}>{section.label}</option>)}</select></Field>
          <Field label="Width"><select className="select" value={draft.width} onChange={event => setDraft({ ...draft, width: event.target.value as FormField["width"] })}><option value="half">Half row</option><option value="full">Full row</option></select></Field>
        </div>
        {choices && <Field label="Choices" hint="Up to 1,000 choices; one choice per line."><textarea className="input" rows={4} value={draft.options.join("\n")} onChange={event => setDraft({ ...draft, options: event.target.value.split("\n").slice(0, 1000) })} /></Field>}
        <Field label="Help text" hint="Shown under the field on lead records."><textarea className="input" rows={2} maxLength={300} value={draft.help_text} onChange={event => setDraft({ ...draft, help_text: event.target.value })} /></Field>
        <div className="fb-form-group">
          <h3>Rules</h3>
          <label className="check-row"><input type="checkbox" checked={draft.required || nameField} disabled={nameField} onChange={event => setDraft({ ...draft, required: event.target.checked })} />Required</label>
          {custom && numeric && <div className="fb-form-grid">
            <Field label="Minimum"><input className="input" type="number" step="any" value={draft.minimum ?? ""} onChange={event => setDraft({ ...draft, minimum: event.target.value === "" ? null : Number(event.target.value) })} /></Field>
            <Field label="Maximum"><input className="input" type="number" step="any" value={draft.maximum ?? ""} onChange={event => setDraft({ ...draft, maximum: event.target.value === "" ? null : Number(event.target.value) })} /></Field>
          </div>}
          {custom && !choices && !numeric && draft.field_type !== "boolean" && <Field label="Maximum characters"><input className="input" type="number" min={1} max={1000} value={draft.max_length} onChange={event => setDraft({ ...draft, max_length: Number(event.target.value) })} /></Field>}
        </div>
        {custom && <div className="fb-form-group">
          <h3>Visibility</h3>
          <div className="fb-form-grid">
            <Field label="Show when"><select className="select" value={condition?.field || ""} onChange={event => setDraft({ ...draft, visible_when: event.target.value ? { field: event.target.value, operator: "not_empty", value: null } : null })}><option value="">Always visible</option>{schema.fields.filter(item => identity(item) !== identity(draft)).map(item => <option key={identity(item)} value={identity(item)}>{item.label}</option>)}</select></Field>
            {condition && <Field label="Condition"><select className="select" value={condition.operator} onChange={event => setDraft({ ...draft, visible_when: { ...condition, operator: event.target.value as Condition["operator"] } })}><option value="not_empty">Has an answer</option><option value="empty">Is unanswered</option><option value="equals">Equals</option><option value="not_equals">Does not equal</option></select></Field>}
          </div>
          {condition && (condition.operator === "equals" || condition.operator === "not_equals") && <Field label="Comparison value">
            {dependency?.field_type === "boolean"
              ? <select className="select" value={String(condition.value ?? "")} onChange={event => setDraft({ ...draft, visible_when: { ...condition, value: event.target.value === "" ? null : event.target.value === "true" } })}><option value="">Not set</option><option value="true">Yes</option><option value="false">No</option></select>
              : <input className="input" type={dependencyNumeric ? "number" : "text"} value={String(condition.value ?? "")} onChange={event => setDraft({ ...draft, visible_when: { ...condition, value: dependencyNumeric ? (event.target.value === "" ? null : Number(event.target.value)) : event.target.value } })} />}
          </Field>}
        </div>}
      </fieldset>
      <DialogFooter>
        <Button variant="outline" onClick={onCancel}>Cancel</Button>
        <Button disabled={!canSave} onClick={save}>Save field</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>;
}
