"use client";

import { useState } from "react";
import { ArrowDown, ArrowUp, Plus, Trash2 } from "lucide-react";
import type { FormSection } from "@/lib/lead-form";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";

const MAX_SECTIONS = 30;

export default function SectionsDialog({ sections, disabled, onChange, onClose }: {
  sections: FormSection[]; disabled: boolean; onChange: (sections: FormSection[]) => void; onClose: () => void;
}) {
  const [label, setLabel] = useState("");
  const name = label.trim();
  const full = sections.length >= MAX_SECTIONS;

  function add() {
    if (!name || full) return;
    onChange([...sections, { id: `section_${crypto.randomUUID().replaceAll("-", "")}`, label: name, fields: [] }]);
    setLabel("");
  }
  function move(index: number, step: -1 | 1) {
    const next = [...sections];
    [next[index], next[index + step]] = [next[index + step], next[index]];
    onChange(next);
  }

  return <Dialog open onOpenChange={open => { if (!open) onClose(); }}>
    <DialogContent size="md">
      <DialogHeader>
        <DialogTitle>Manage sections</DialogTitle>
        <DialogDescription>Sections group fields on the lead record. The first section always stays at the top.</DialogDescription>
      </DialogHeader>
      <fieldset className="fb-form" disabled={disabled}>
        <div className="fb-sections-list">{sections.map((section, index) => <div key={section.id} className="fb-section-row">
          <input className="input" aria-label={`Section ${index + 1} name`} value={section.label} maxLength={80} onChange={event => onChange(sections.map(item => item.id === section.id ? { ...item, label: event.target.value } : item))} />
          <div className="fb-order">
            <Button variant="ghost" size="icon" title={`Move ${section.label} up`} aria-label={`Move ${section.label} up`} disabled={index < 2} onClick={() => move(index, -1)}><ArrowUp size={14} /></Button>
            <Button variant="ghost" size="icon" title={`Move ${section.label} down`} aria-label={`Move ${section.label} down`} disabled={index === 0 || index === sections.length - 1} onClick={() => move(index, 1)}><ArrowDown size={14} /></Button>
          </div>
          <Button variant="ghost" size="icon" title="Delete empty section" aria-label={`Delete ${section.label}`} disabled={index === 0 || section.fields.length > 0} onClick={() => onChange(sections.filter(item => item.id !== section.id))}><Trash2 size={16} /></Button>
        </div>)}</div>
        <div className="fb-add-section">
          <input className="input" aria-label="New section name" placeholder="New section name" value={label} maxLength={80} onChange={event => setLabel(event.target.value)} onKeyDown={event => { if (event.key === "Enter") { event.preventDefault(); add(); } }} />
          <Button variant="outline" disabled={!name || full} onClick={add}><Plus size={16} />Add section</Button>
        </div>
        {full && <p className="small muted">You can add up to {MAX_SECTIONS} sections.</p>}
      </fieldset>
      <DialogFooter><Button onClick={onClose}>Done</Button></DialogFooter>
    </DialogContent>
  </Dialog>;
}
