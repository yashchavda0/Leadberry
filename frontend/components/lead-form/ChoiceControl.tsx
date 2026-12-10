"use client";

import { useMemo, useState } from "react";
import { X } from "lucide-react";
import Icon from "@/components/Icon";
import ScrollArea from "@/components/ScrollArea";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Badge } from "@/components/ui/badge";
import type { Answer, FormField } from "@/lib/lead-form";

export default function ChoiceControl({ field, label, options, value, onChange, disabled, required, mode, nullable }: {
  field: FormField;
  label: string;
  options: string[];
  value: Answer;
  onChange: (value: Answer) => void;
  disabled?: boolean;
  required?: boolean;
  mode?: "radio" | "checkbox";
  nullable?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const selected = Array.isArray(value) ? value : [];
  const choices = nullable && options[0] === ""
    ? options.slice(1)
    : nullable && field.field_type === "boolean"
      ? options
      : options;
  const filtered = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    return needle ? choices.filter(option => option && option.toLocaleLowerCase().includes(needle)) : choices;
  }, [choices, query]);
  const display = Array.isArray(value) ? `${value.length} selected` : typeof value === "boolean" ? (value ? "Yes" : "No") : typeof value === "string" && value ? value : "Choose...";
  const radioListClass = `choice-option-list${options.length <= 12 ? " choice-option-list-radio" : ""}`;
  const badges = selected.length > 0 && <div className="choice-selected-badges" aria-label={`${label} selected options`}>{selected.map(option => <Badge key={option} variant="outline" className="choice-selected-badge"><span>{option}</span><button type="button" aria-label={`Remove ${option} from ${label}`} disabled={disabled} onClick={() => onChange(selected.filter(item => item !== option))}><X size={13} aria-hidden="true" /></button></Badge>)}</div>;

  if (mode === "checkbox" || mode === "radio" && options.length > 12) {
    return <div className="choice-large">
      {mode === "checkbox" && badges}
      <Popover open={open} onOpenChange={next => { setOpen(next); if (!next) setQuery(""); }}>
        <PopoverTrigger asChild><button type="button" className="choice-picker-trigger" disabled={disabled} aria-label={label} aria-required={required}><span>{mode === "checkbox" ? selected.length ? `${selected.length} selected` : "Select options..." : display}</span><Icon name="chevron" size={14} /></button></PopoverTrigger>
        <PopoverContent align="start" className="choice-picker-popover">
          <input className="input choice-picker-search" type="search" aria-label={`Search ${label}`} placeholder="Search options" value={query} onChange={event => setQuery(event.target.value)} />
          {mode === "radio" && value !== null && value !== undefined && <button type="button" className="choice-picker-option choice-picker-empty" onClick={() => { onChange(null); setOpen(false); setQuery(""); }}>Clear selection</button>}
          <ScrollArea maxHeight={240} label={`${label} options`}>
            <fieldset className="choice-picker-group" role={mode === "radio" ? "radiogroup" : "group"} aria-label={`${label} choices`} aria-required={required}>
              <div className="choice-option-list">{filtered.map(option => {
                const checked = mode === "radio" ? value === option : selected.includes(option);
                return <label className={`choice-option${checked ? " is-selected" : ""}`} key={option}><input type={mode} name={mode === "radio" ? field.key : undefined} checked={checked} onChange={event => { if (mode === "radio") { onChange(option); setOpen(false); setQuery(""); } else onChange(event.target.checked ? [...selected, option] : selected.filter(item => item !== option)); }} /><span>{option}</span></label>;
              })}</div>
            </fieldset>
          </ScrollArea>
          {!filtered.length && <p className="choice-picker-no-results" role="status">No matching options.</p>}
        </PopoverContent>
      </Popover>
    </div>;
  }

  if (mode === "radio") {
    return <fieldset className="choice-radio-list" role="radiogroup" aria-label={label} aria-required={required} disabled={disabled}>
      {options.length > 12 ? <ScrollArea maxHeight={260} label={`${label} options`}><div className="choice-option-list">{options.map(option => <label className={`choice-option${value === option ? " is-selected" : ""}`} key={option}><input type="radio" name={field.key} value={option} checked={value === option} onChange={() => onChange(option)} /><span>{option}</span></label>)}</div></ScrollArea> : <div className={radioListClass}>{options.map(option => <label className={`choice-option${value === option ? " is-selected" : ""}`} key={option}><input type="radio" name={field.key} value={option} checked={value === option} onChange={() => onChange(option)} /><span>{option}</span></label>)}</div>}
      {value !== null && value !== undefined && <button type="button" className="choice-clear" onClick={() => onChange(null)} disabled={disabled}>Clear</button>}
    </fieldset>;
  }

  if (mode === "checkbox") {
    return <fieldset className="choice-checkbox-list" aria-label={label} aria-required={required} disabled={disabled}>
      {badges}
      {options.length > 12 ? <ScrollArea maxHeight={260} label={`${label} options`}><div className="choice-option-list">{options.map(option => <label className={`choice-option${selected.includes(option) ? " is-selected" : ""}`} key={option}><input type="checkbox" checked={selected.includes(option)} onChange={event => onChange(event.target.checked ? [...selected, option] : selected.filter(item => item !== option))} /><span>{option}</span></label>)}</div></ScrollArea> : <div className="choice-option-list">{options.map(option => <label className={`choice-option${selected.includes(option) ? " is-selected" : ""}`} key={option}><input type="checkbox" checked={selected.includes(option)} onChange={event => onChange(event.target.checked ? [...selected, option] : selected.filter(item => item !== option))} /><span>{option}</span></label>)}</div>}
    </fieldset>;
  }

  return <Popover open={open} onOpenChange={next => { setOpen(next); if (!next) setQuery(""); }}>
    <PopoverTrigger asChild><button type="button" className="choice-picker-trigger" disabled={disabled} aria-label={label} aria-required={required}><span>{display}</span><Icon name="chevron" size={14} /></button></PopoverTrigger>
    <PopoverContent align="start" className="choice-picker-popover">
      {choices.length > 8 && <input className="input choice-picker-search" type="search" aria-label={`Search ${label}`} placeholder="Search options" value={query} onChange={event => setQuery(event.target.value)} />}
      {nullable && <button type="button" className="choice-picker-option choice-picker-empty" onClick={() => { onChange(null); setOpen(false); }}>Not provided</button>}
      <ScrollArea maxHeight={280} label={`${label} options`}><div className="choice-picker-options">{filtered.map(option => <button type="button" className="choice-picker-option" key={option} onClick={() => { onChange(field.field_type === "boolean" ? option === "Yes" : option); setOpen(false); }}><span>{option}</span>{(field.field_type === "boolean" ? (value === (option === "Yes")) : value === option) && <Icon name="check" size={14} />}</button>)}</div></ScrollArea>
      {choices.length > 8 && filtered.length === 0 && <p className="choice-picker-empty">No matching options.</p>}
    </PopoverContent>
  </Popover>;
}
