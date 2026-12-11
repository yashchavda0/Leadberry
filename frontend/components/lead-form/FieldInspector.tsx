"use client";

import { useEffect, useState } from "react";
import { FIELD_TYPES, identity, type FormField, type FormSchema } from "@/lib/lead-form";
import { Field } from "@/components/Ui";
import { Button } from "@/components/ui/button";
import { Archive, Plus, Trash2 } from "lucide-react";

function ChoiceOptions({ field, onChange }: { field: FormField; onChange: (field: FormField) => void }) {
  const [bulkText, setBulkText] = useState(field.options.join("\n"));

  useEffect(() => setBulkText(field.options.join("\n")), [field.options]);

  function replaceOptions() {
    const options = bulkText.split(/\r?\n/).map(option => option.trim()).filter(Boolean).slice(0, 1000);
    if (options.length) onChange({ ...field, options });
  }

  return <div className="field-options-editor">
    <div className="field-options-heading"><span>Options</span><span className="small muted">{field.options.length} total</span></div>
    <div className="field-option-list">
      {field.options.map((option, index) => <div className="field-option-row" key={`${identity(field)}-${index}`}>
        <span className="field-option-index" aria-hidden="true">{index + 1}</span>
        <input className="input" aria-label={`Option ${index + 1}`} placeholder={`Option ${index + 1}`} value={option} maxLength={100} onChange={event => onChange({ ...field, options: field.options.map((item, itemIndex) => itemIndex === index ? event.target.value : item) })} />
        <Button type="button" variant="ghost" size="icon" title={`Remove option ${index + 1}`} aria-label={`Remove option ${index + 1}`} disabled={field.options.length <= 1} onClick={() => onChange({ ...field, options: field.options.filter((_, itemIndex) => itemIndex !== index) })}><Trash2 size={16} /></Button>
      </div>)}
      <Button className="field-option-add" type="button" variant="outline" disabled={field.options.length >= 1000} onClick={() => onChange({ ...field, options: [...field.options, `Option ${field.options.length + 1}`] })}><Plus size={16} />Add option</Button>
      <details className="field-options-bulk">
        <summary>Paste or replace options</summary>
        <textarea className="input" rows={4} aria-label="Options, one per line" placeholder="Enter one option per line" value={bulkText} onChange={event => setBulkText(event.target.value)} />
        <div className="field-options-bulk-actions"><span className="small muted">One option per line</span><Button type="button" variant="outline" onClick={replaceOptions}>Replace options</Button></div>
      </details>
    </div>
  </div>;
}

export default function FieldInspector({ field, schema, onChange, onRetire, disabled }: { field: FormField; schema: FormSchema; onChange: (field: FormField) => void; onRetire: (field: FormField) => void; disabled: boolean }) {
  const custom = field.source === "custom";
  const choices = ["select", "radio", "multiselect", "checkboxes"].includes(field.field_type);
  const condition = field.visible_when;
  return <aside className="form-builder-inspector" aria-label="Field settings"><h2>Field settings</h2><code className="small muted">{identity(field)}</code>
    <fieldset disabled={disabled}>
      <Field label="Label"><input className="input" value={field.label} maxLength={100} onChange={event => onChange({ ...field, label: event.target.value })} /></Field>
      {custom && <Field label="Type"><select className="select" value={field.field_type} onChange={event => {
        const type = event.target.value as FormField["field_type"];
        onChange({ ...field, field_type: type, options: ["select", "radio", "multiselect", "checkboxes"].includes(type) ? field.options.length ? field.options : ["Option 1", "Option 2"] : [] });
      }}>{Object.entries(FIELD_TYPES).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></Field>}
      {choices && <ChoiceOptions field={field} onChange={onChange} />}
      <Field label="Help text"><textarea className="input" rows={2} maxLength={300} value={field.help_text} onChange={event => onChange({ ...field, help_text: event.target.value })} /></Field>
      <Field label="Width"><select className="select" value={field.width} onChange={event => onChange({ ...field, width: event.target.value as "half" | "full" })}><option value="half">Half row</option><option value="full">Full row</option></select></Field>
      <label className="check-row"><input type="checkbox" checked={field.required || field.source === "builtin" && field.key === "name"} disabled={disabled || field.source === "builtin" && field.key === "name"} onChange={event => onChange({ ...field, required: event.target.checked })} />Required</label>
      {custom && <details><summary>Validation &amp; visibility</summary>
        {["number", "integer"].includes(field.field_type) ? <div className="form-grid"><Field label="Minimum"><input className="input" type="number" step="any" value={field.minimum ?? ""} onChange={event => onChange({ ...field, minimum: event.target.value === "" ? null : Number(event.target.value) })} /></Field><Field label="Maximum"><input className="input" type="number" step="any" value={field.maximum ?? ""} onChange={event => onChange({ ...field, maximum: event.target.value === "" ? null : Number(event.target.value) })} /></Field></div> : !choices && field.field_type !== "boolean" && <Field label="Maximum characters"><input className="input" type="number" min={1} max={1000} value={field.max_length} onChange={event => onChange({ ...field, max_length: Number(event.target.value) })} /></Field>}
        <Field label="Show when"><select className="select" value={condition?.field || ""} onChange={event => onChange({ ...field, visible_when: event.target.value ? { field: event.target.value, operator: "not_empty", value: null } : null })}><option value="">Always visible</option>{schema.fields.filter(item => identity(item) !== identity(field)).map(item => <option key={identity(item)} value={identity(item)}>{item.label}</option>)}</select></Field>
        {condition && <><Field label="Condition"><select className="select" value={condition.operator} onChange={event => onChange({ ...field, visible_when: { ...condition, operator: event.target.value as typeof condition.operator } })}><option value="not_empty">Has an answer</option><option value="empty">Is unanswered</option><option value="equals">Equals</option><option value="not_equals">Does not equal</option></select></Field>
          {["equals", "not_equals"].includes(condition.operator) && <Field label="Comparison value">{(() => {
            const dependency = schema.fields.find(item => identity(item) === condition.field);
            if (dependency?.field_type === "boolean") return <select className="select" value={String(condition.value ?? "")} onChange={event => onChange({ ...field, visible_when: { ...condition, value: event.target.value === "" ? null : event.target.value === "true" } })}><option value="">Not provided</option><option value="true">Yes</option><option value="false">No</option></select>;
            return <input className="input" type={dependency && ["number", "integer"].includes(dependency.field_type) ? "number" : "text"} value={String(condition.value ?? "")} onChange={event => onChange({ ...field, visible_when: { ...condition, value: dependency && ["number", "integer"].includes(dependency.field_type) ? event.target.value === "" ? null : Number(event.target.value) : event.target.value } })} />;
          })()}</Field>}</>}
      </details>}
      {custom && <Button type="button" variant="outline" onClick={() => onRetire(field)}><Archive size={16} />Retire field</Button>}
    </fieldset>
  </aside>;
}