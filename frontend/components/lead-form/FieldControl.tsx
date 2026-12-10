"use client";

import { useId, useState } from "react";
import { Info } from "lucide-react";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import ChoiceControl from "./ChoiceControl";
import { type Answer, type FormField, hasAnswer } from "@/lib/lead-form";

export default function FieldControl({ field, value, onChange, disabled = false, readOnly = false, required = false, detailLayout = false }: {
  field: FormField; value: Answer | undefined; onChange: (value: Answer) => void; disabled?: boolean; readOnly?: boolean; required?: boolean; detailLayout?: boolean;
}) {
  const inputId = useId();
  const hintId = `${inputId}-hint`;
  const [helpOpen, setHelpOpen] = useState(false);
  const text = value === null || value === undefined ? "" : String(value);
  const type = field.source === "builtin" && field.key === "email" ? "email" : field.source === "builtin" && field.key === "phone" ? "phone" : field.field_type;
  const common = { id: inputId, "aria-label": field.label, "aria-describedby": field.help_text ? hintId : undefined, disabled, required, className: "input", placeholder: detailLayout ? "Not provided" : undefined };
  const selected = Array.isArray(value) ? value : [];
  function localDateTime() {
    if (!text) return "";
    const date = new Date(text);
    return Number.isNaN(date.valueOf()) ? "" : new Date(date.valueOf() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  }
  let control;
  if (readOnly) control = <div className="schema-read-value">{disabled ? "Restricted" : !hasAnswer(value) ? <span className="muted">Not provided</span> : Array.isArray(value) ? value.join(", ") : typeof value === "boolean" ? value ? "Yes" : "No" : type === "datetime" ? new Date(text).toLocaleString() : text}</div>;
  else if (type === "textarea") control = <textarea {...common} rows={3} maxLength={field.source === "builtin" && field.key === "enquiry" ? 10000 : field.max_length} value={text} onChange={event => onChange(event.target.value)} />;
  else if (type === "boolean") control = <ChoiceControl field={field} label={field.label} options={["Yes", "No"]} value={value ?? null} onChange={onChange} disabled={disabled} required={required} nullable />;
  else if (type === "select") control = <ChoiceControl field={field} label={field.label} options={["", ...field.options]} value={text === "" ? null : (value ?? null)} onChange={onChange} disabled={disabled} required={required} nullable />;
  else if (type === "radio") control = <ChoiceControl field={field} label={field.label} options={field.options} value={value ?? null} onChange={onChange} disabled={disabled} required={required} mode="radio" />;
  else if (type === "checkboxes" || type === "multiselect") control = <ChoiceControl field={field} label={field.label} options={field.options} value={selected} onChange={onChange} disabled={disabled} required={required} mode="checkbox" />;
  else control = <input {...common} type={type === "phone" ? "tel" : type === "integer" ? "number" : type === "datetime" ? "datetime-local" : type} step={type === "number" ? "any" : type === "integer" ? "1" : undefined} min={field.minimum ?? undefined} max={field.maximum ?? undefined} maxLength={field.source === "builtin" ? field.key === "email" ? 320 : field.key === "phone" ? 40 : ["city", "state"].includes(field.key) ? 100 : field.key === "tags" ? 1039 : 200 : field.max_length} value={type === "datetime" ? localDateTime() : text} onChange={event => onChange(type === "number" || type === "integer" ? event.target.value === "" ? null : Number(event.target.value) : type === "datetime" ? event.target.value ? new Date(event.target.value).toISOString() : null : event.target.value)} />;
  return <div className={`schema-field${field.width === "full" ? " is-full" : ""}`} data-field-key={`${field.source}:${field.key}`}>
    <div className="field-label"><label htmlFor={readOnly || type === "radio" || type === "checkboxes" || type === "multiselect" ? undefined : inputId}>{field.label}{required && !readOnly && <span className="schema-required" aria-hidden="true"> *</span>}</label>{field.help_text && <Tooltip open={helpOpen} onOpenChange={setHelpOpen}><TooltipTrigger asChild><button type="button" className="schema-help" aria-label={`Help for ${field.label}`} onPointerDown={event => { if (event.pointerType === "touch") event.preventDefault(); }} onClick={event => { event.preventDefault(); setHelpOpen(open => !open); }}><Info size={15} aria-hidden="true" /></button></TooltipTrigger><TooltipContent className="schema-help-tooltip">{field.help_text}</TooltipContent></Tooltip>}</div>
    {control}{field.help_text && <span className="sr-only" id={hintId}>{field.help_text}</span>}
  </div>;
}