"use client";

import { useState } from "react";
import ScrollArea from "@/components/ScrollArea";
import ColumnActions from "@/components/ColumnActions";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

export type PickerColumn = { key: string; label: string; locked?: boolean };

export default function ColumnPicker({ columns, selected, defaults, onChange, flipWhenNeeded = false }: {
  columns: PickerColumn[]; selected: string[]; defaults: string[]; onChange: (next: string[]) => void; flipWhenNeeded?: boolean;
}) {
  const locked = columns.filter(column => column.locked).map(column => column.key);
  const [open, setOpen] = useState(false);
  const actions = <ColumnActions onShowAll={() => onChange(columns.map(column => column.key))} onClear={() => onChange(locked)} onReset={() => onChange(defaults)} />;
  const options = columns.map(column => <label key={column.key}>
      <input type="checkbox" checked={column.locked || selected.includes(column.key)} disabled={column.locked}
        onChange={event => onChange(columns.filter(item => item.locked || (item.key === column.key ? event.target.checked : selected.includes(item.key))).map(item => item.key))} />
      <span>{column.label}</span>
    </label>);
  if (flipWhenNeeded) return <Popover open={open} onOpenChange={setOpen}>
    <PopoverTrigger asChild><Button variant="outline" className="related-column-picker-trigger">Columns</Button></PopoverTrigger>
    <PopoverContent align="end" side="bottom" collisionPadding={12} className="related-column-picker-content">
      {actions}<div className="related-column-options" role="group" aria-label="Columns">{options}</div>
    </PopoverContent>
  </Popover>;
  return <details className="column-picker"><summary className="btn">Columns</summary><div className="column-picker-menu">{actions}<ScrollArea maxHeight="60vh" label="Columns">{options}</ScrollArea></div></details>;
}
