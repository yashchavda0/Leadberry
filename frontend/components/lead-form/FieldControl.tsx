"use client";

import { useId } from "react";
import { type Answer, type FormField, hasAnswer } from "@/lib/lead-form";

export default function FieldControl({ field, value, onChange, disabled = false, readOnly = false, required = false }: {
  field: FormField; value: Answer | undefined; onChange: (value: Answer) => void; disabled?: boolean; readOnly?: boolean; required?: boolean;
}) {
  const inputId = useId();
  const hintId = `${inputId}-hint`;
  const text = value === null || value === undefined ? "" : String(value);
  const type = field.source === "builtin" && field.key === "email" ? "email" : field.source === "builtin" && field.key === "phone" ? "phone" : field.field_type;
  const common = { id: inputId, "aria-label": field.label, "aria-describedby": field.help_text ? hintId : undefined, disabled, required, className: "input" };
  const selected = Array.isArray(value) ? value : [];
  function localDateTime() {
    if (!text) return "";
    const date = new Date(text);
    return Number.isNaN(date.valueOf()) ? "" : new Date(date.valueOf() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  }
  let control;
  if (readOnly) control = <div className="schema-read-value">{disabled ? "Restricted" : !hasAnswer(value) ? <span className="muted">Not provided</span> : Array.isArray(value) ? value.join(", ") : typeof value === "boolean" ? value ? "Yes" : "No" : type === "datetime" ? new Date(text).toLocaleString() : text}</div>;
  else if (type === "textarea") control = <textarea {...common} rows={3} maxLength={field.source === "builtin" && field.key === "enquiry" ? 10000 : field.max_length} value={text} onChange={event => onChange(event.target.value)} />;
  else if (type === "boolean") control = <select {...common} className="select" value={text} onChange={event => onChange(event.target.value === "" ? null : event.target.value === "true")}><option value="">Not provided</option><option value="true">Yes</option><option value="false">No</option></select>;
  else if (type === "select") control = <select {...common} className="select" value={text} onChange={event => onChange(event.target.value)}><option value="">Choose...</option>{field.options.map(option => <option key={option} value={option}>{option}</option>)}</select>;
  else if (type === "radio") control = <fieldset className="schema-choices" role="radiogroup" aria-label={field.label} aria-required={required} disabled={disabled}>{field.options.map(option => <label key={option}><input type="radio" name={inputId} value={option} checked={value === option} onChange={() => onChange(option)} />{option}</label>)}<button type="button" className="schema-clear" onClick={() => onChange(null)} disabled={disabled || !hasAnswer(value)}>Clear</button></fieldset>;
  else if (type === "checkboxes" || type === "multiselect") control = <fieldset className="schema-choices" aria-label={field.label} aria-required={required} disabled={disabled}>{field.options.map(option => <label key={option}><input type="checkbox" checked={selected.includes(option)} onChange={event => onChange(event.target.checked ? [...selected, option] : selected.filter(item => item !== option))} />{option}</label>)}</fieldset>;
  else control = <input {...common} type={type === "phone" ? "tel" : type === "integer" ? "number" : type === "datetime" ? "datetime-local" : type} step={type === "number" ? "any" : type === "integer" ? "1" : undefined} min={field.minimum ?? undefined} max={field.maximum ?? undefined} maxLength={field.source === "builtin" ? field.key === "email" ? 320 : field.key === "phone" ? 40 : ["city", "state"].includes(field.key) ? 100 : field.key === "tags" ? 1039 : 200 : field.max_length} value={type === "datetime" ? localDateTime() : text} onChange={event => onChange(type === "number" || type === "integer" ? event.target.value === "" ? null : Number(event.target.value) : type === "datetime" ? event.target.value ? new Date(event.target.value).toISOString() : null : event.target.value)} />;
  return <div className={`schema-field${field.width === "full" ? " is-full" : ""}`} data-field-key={`${field.source}:${field.key}`}>
    <label htmlFor={type === "radio" || type === "checkboxes" || type === "multiselect" ? undefined : inputId} className="field-label">{field.label}{required && !readOnly && <span aria-hidden="true"> *</span>}</label>
    {control}{field.help_text && <span className="hint" id={hintId}>{field.help_text}</span>}
  </div>;
}