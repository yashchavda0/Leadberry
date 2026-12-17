"use client";

import { useEffect, useId, useRef, useState } from "react";
import { usePaged } from "@/lib/hooks";
import { Button } from "./ui/button";
import { ErrorNotice, Loading, Pagination } from "./Ui";
import Icon from "./Icon";
import ScrollArea from "./ScrollArea";

type Choice = { id: string; name?: string; display_name?: string; status?: string; is_active?: boolean; company?: string; phone?: string | null; email?: string | null };

export default function LeadAssignmentPicker({ path, label, value, onChange, initialLabel, emptyLabel = "Unassigned", allowEmpty = true, requireActiveStatus = true, showLeadDetails = false }: {
  path: string; label: string; value: string; onChange: (id: string, name: string) => void; initialLabel?: string; emptyLabel?: string; allowEmpty?: boolean; requireActiveStatus?: boolean; showLeadDetails?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<{ id: string; name: string } | null>(null);
  const labelId = useId();
  const listId = useId();
  const rootRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const timer = setTimeout(() => setSearch(text.trim()), 250);
    return () => clearTimeout(timer);
  }, [text]);
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => { if (!rootRef.current?.contains(event.target as Node)) setOpen(false); };
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("mousedown", onPointerDown); document.removeEventListener("keydown", onKey); };
  }, [open]);
  const list = usePaged<Choice>(open ? `${path}?q=${encodeURIComponent(search)}` : null, 100);
  const current = list.data?.data.find(item => item.id === value);
  const name = !value ? emptyLabel : selected?.id === value ? selected.name : current?.display_name || current?.name || initialLabel || "Selected";
  function choose(id: string, name: string) {
    setSelected({ id, name }); onChange(id, name); setOpen(false); setText(""); setSearch("");
  }
  return <div className="lead-assignment-picker" ref={rootRef}><span id={labelId}>{label}</span>
    <div className="lead-assignment-combo">
      <input className="input lead-assignment-input" role="combobox" aria-labelledby={labelId} aria-haspopup="listbox" aria-expanded={open} aria-controls={listId} aria-autocomplete="list" placeholder="Type to search" maxLength={200} value={open ? text : name} onFocus={() => setOpen(true)} onChange={event => { setText(event.target.value); setOpen(true); }} />
      <button type="button" className="lead-assignment-toggle" aria-label={`Show ${label.toLowerCase()} list`} onClick={() => setOpen(value => !value)}><Icon name="chevron" /></button>
    </div>
    {open && <div className="lead-assignment-menu">
      <ErrorNotice error={list.error} />{list.error && <Button type="button" variant="outline" onClick={list.reload}>Retry</Button>}
      <ScrollArea label={`${label} options`} maxHeight={220}>
      <div id={listId} className="lead-assignment-options" role="listbox" aria-label={`${label} options`}>
        {allowEmpty && <button type="button" className="lead-assignment-option" aria-pressed={!value} onClick={() => choose("", "")}><span>{emptyLabel}</span>{!value && <Icon name="check" />}</button>}
        {list.loading ? <Loading /> : list.data?.data.map(item => <button type="button" className="lead-assignment-option" key={item.id} aria-pressed={item.id === value} disabled={requireActiveStatus && (item.status ? item.status !== "active" : item.is_active === false)} onClick={() => choose(item.id, item.display_name || item.name || item.id)}><span>{item.display_name || item.name || item.id}{showLeadDetails && [item.company, item.phone, item.email].filter(Boolean).length > 0 && <small className="lead-picker-details muted">{[item.company, item.phone, item.email].filter(Boolean).join(" | ")}</small>}</span>{item.id === value && <Icon name="check" />}{item.is_active === false && <span className="small muted">Inactive</span>}</button>)}
        {!list.loading && !list.error && !list.data?.data.length && <p className="muted">No matches found.</p>}
      </div>
      </ScrollArea>
      {(list.hasPrevious || list.data?.next_cursor) && <Pagination list={list} />}
    </div>}
  </div>;
}