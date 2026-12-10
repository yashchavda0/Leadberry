"use client";

import { useEffect, useState } from "react";
import { ArrowDown, ArrowUp, Layers, Pencil, Plus, Redo2, Save, Search, Undo2, Upload } from "lucide-react";
import { crm, errorMessage } from "@/lib/crm";
import { type Condition, duplicateLabelFields, FIELD_TYPES, type FormDraft, type FormField, type FormSchema, type FormSection, identity } from "@/lib/lead-form";
import { useSession } from "@/components/Session";
import { useNotify } from "@/components/Notifications";
import ConfirmDialog from "@/components/ConfirmDialog";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import FieldDialog, { type EditTarget } from "./FieldDialog";
import SectionsDialog from "./SectionsDialog";
import "./lead-form.css";

type Row = { id: string; section: FormSection; position: number; field: FormField };

const OPERATOR_LABEL: Record<Condition["operator"], string> = {
  not_empty: "has an answer",
  empty: "is unanswered",
  equals: "equals a value",
  not_equals: "does not equal a value",
};

export default function FormDesigner({ initial }: { initial: FormDraft }) {
  const { can } = useSession();
  const notify = useNotify();
  const [history, setHistory] = useState<FormSchema[]>([initial.definition]);
  const [cursor, setCursor] = useState(0);
  const schema = history[cursor];
  const [version, setVersion] = useState(initial.version);
  const [revision, setRevision] = useState(initial.published_revision);
  const [saved, setSaved] = useState(JSON.stringify(initial.definition));
  const [sectionFilter, setSectionFilter] = useState("all");
  const [query, setQuery] = useState("");
  const [editTarget, setEditTarget] = useState<EditTarget | null>(null);
  const [sectionsOpen, setSectionsOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [confirmation, setConfirmation] = useState<"publish" | "discard" | null>(null);
  const canManage = can("settings.manage");
  const editable = canManage && !busy;
  const dirty = JSON.stringify(schema) !== saved;
  const activeSection = schema.sections.some(item => item.id === sectionFilter) ? sectionFilter : "all";
  const search = query.trim().toLowerCase();

  const rows: Row[] = schema.sections.flatMap(section => section.fields.flatMap((id, position) => {
    const field = schema.fields.find(item => identity(item) === id);
    return field ? [{ id, section, position, field }] : [];
  }));
  const visibleRows = rows.filter(row => (activeSection === "all" || row.section.id === activeSection)
    && (!search || row.field.label.toLowerCase().includes(search) || row.field.key.toLowerCase().includes(search)));

  useEffect(() => {
    const handler = (event: BeforeUnloadEvent) => { if (dirty) event.preventDefault(); };
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, [dirty]);

  function change(next: FormSchema) {
    if (!editable) return;
    const updated = [...history.slice(0, cursor + 1), next].slice(-50);
    setHistory(updated); setCursor(updated.length - 1);
  }

  function moveField(sectionId: string, position: number, step: -1 | 1) {
    change({
      ...schema,
      sections: schema.sections.map(section => {
        if (section.id !== sectionId) return section;
        const fields = [...section.fields];
        const target = position + step;
        [fields[position], fields[target]] = [fields[target], fields[position]];
        return { ...section, fields };
      }),
    });
  }

  function saveField(target: EditTarget, field: FormField, sectionId: string) {
    if (!editable) return;
    const id = identity(field);
    const previous = target.key ?? id;
    if (target.key === null && schema.fields.filter(item => item.source === "custom").length >= 200) {
      notify.warning("You can add up to 200 custom fields.");
      return;
    }
    const fields = target.key === null ? [...schema.fields, field] : schema.fields.map(item => identity(item) === previous ? field : item);
    const duplicates = duplicateLabelFields(fields);
    if (duplicates.length) {
      notify.warning(`Field name "${duplicates[0]}" is already in use. Use a unique name.`);
      return;
    }
    const sections = schema.sections.map(section => {
      const others = section.fields.filter(item => item !== previous);
      if (section.id !== sectionId) return { ...section, fields: others };
      const position = section.fields.indexOf(previous);
      if (position < 0) return { ...section, fields: [...others, id] };
      return { ...section, fields: [...others.slice(0, position), id, ...others.slice(position)] };
    });
    change({ ...schema, fields, sections });
    setEditTarget(null);
  }

  function openAdd() {
    if (schema.fields.filter(item => item.source === "custom").length >= 200) {
      notify.warning("You can add up to 200 custom fields.");
      return;
    }
    const key = `field_${crypto.randomUUID().replaceAll("-", "")}`;
    const existingNames = new Set(schema.fields.map(item => item.label.trim().toLocaleLowerCase()));
    let label = "Untitled field";
    let suffix = 2;
    while (existingNames.has(label.toLocaleLowerCase())) label = `Untitled field ${suffix++}`;
    const field: FormField = { source: "custom", key, label, field_type: "text", options: [], required: false, help_text: "", width: "half", minimum: null, maximum: null, max_length: 1000, visible_when: null };
    setEditTarget({ key: null, sectionId: activeSection === "all" ? "lead" : activeSection, field });
  }

  function openEdit(row: Row) {
    setEditTarget({ key: row.id, sectionId: row.section.id, field: row.field });
  }

  function conditionText(field: FormField) {
    const condition = field.visible_when;
    if (!condition) return "Always";
    const dependency = schema.fields.find(item => identity(item) === condition.field);
    return `${dependency?.label ?? "Another field"} ${OPERATOR_LABEL[condition.operator]}`;
  }

  async function saveDraft() {
    const definition = { ...schema, fields: schema.fields.map(item => ({ ...item, options: item.options.map(option => option.trim()).filter(Boolean) })) };
    const duplicates = duplicateLabelFields(definition.fields);
    if (duplicates.length) {
      throw new Error(`Field name "${duplicates[0]}" is used more than once. Use a unique name.`);
    }
    const result = await crm<{ version: number }>("/lead-form/draft", { method: "PUT", body: JSON.stringify({ version, definition }) });
    setVersion(result.version); setSaved(JSON.stringify(schema));
    return result.version;
  }

  async function action(type: "save" | "publish" | "discard") {
    setBusy(true);
    try {
      if (type === "discard") {
        if (version) await crm("/lead-form/discard", { method: "POST", body: JSON.stringify({ version }) });
        const latest = await crm<FormDraft>("/lead-form/draft");
        setHistory([latest.definition]); setCursor(0); setSaved(JSON.stringify(latest.definition)); setVersion(latest.version); setSectionFilter("all"); setQuery("");
      } else {
        const savedVersion = dirty || !version ? await saveDraft() : version;
        if (type === "publish") {
          const result = await crm<{ version: number; revision: number }>("/lead-form/publish", { method: "POST", body: JSON.stringify({ version: savedVersion }) });
          setVersion(result.version); setRevision(result.revision);
        }
      }
      setConfirmation(null);
      notify.success(type === "publish" ? "Lead form published." : type === "discard" ? "Published layout restored." : "Draft saved.");
    } catch (failure) {
      notify.error(errorMessage(failure), { title: "Form could not be saved" });
    } finally {
      setBusy(false);
    }
  }

  return <div className="form-builder">
    <header className="fb-header">
      <div className="fb-title">
        <h1>Dynamic form builder</h1>
        <p className="muted">Choose which fields appear on lead records, their sections, and their order. Changes stay in draft until you publish.</p>
      </div>
      <div className="fb-status">
        <Badge variant="outline">{dirty ? "Unsaved changes" : "All changes saved"}</Badge>
        <span className="small muted">Live revision {revision}</span>
        <div className="fb-bar-group">
          <Button variant="ghost" size="icon" title="Undo" aria-label="Undo" disabled={!editable || cursor === 0} onClick={() => setCursor(cursor - 1)}><Undo2 size={16} /></Button>
          <Button variant="ghost" size="icon" title="Redo" aria-label="Redo" disabled={!editable || cursor === history.length - 1} onClick={() => setCursor(cursor + 1)}><Redo2 size={16} /></Button>
          {canManage && <>
            <Button variant="outline" disabled={!editable} onClick={() => setConfirmation("discard")}>Discard draft</Button>
            <Button variant="outline" disabled={!editable || (!dirty && Boolean(version))} onClick={() => void action("save")}><Save size={16} />Save draft</Button>
            <Button disabled={!editable} onClick={() => setConfirmation("publish")}><Upload size={16} />Publish</Button>
          </>}
        </div>
      </div>
    </header>

    <div className="fb-bar">
      <div className="fb-filters">
        <select className="select" aria-label="Filter by section" value={activeSection} onChange={event => setSectionFilter(event.target.value)}>
          <option value="all">All sections ({rows.length})</option>
          {schema.sections.map(section => <option key={section.id} value={section.id}>{section.label} ({section.fields.length})</option>)}
        </select>
        <div className="fb-search">
          <Search size={14} aria-hidden="true" />
          <input className="input" type="search" placeholder="Search fields" aria-label="Search fields" value={query} onChange={event => setQuery(event.target.value)} />
        </div>
        <span className="small muted">{visibleRows.length} of {rows.length} fields</span>
      </div>
      {canManage && <div className="fb-bar-group">
        <Button variant="outline" disabled={!editable} onClick={() => setSectionsOpen(true)}><Layers size={16} />Manage sections</Button>
        <Button disabled={!editable} onClick={openAdd}><Plus size={16} />Add field</Button>
      </div>}
    </div>

    <section className="card fb-table-card" aria-label="Form fields">
      {visibleRows.length ? <table className="ui-table fb-table">
        <thead>
          <tr><th>Field</th><th>Section</th><th>Type</th><th>Width</th><th>Required</th><th>Show when</th><th className="cell-right">Order and edit</th></tr>
        </thead>
        <tbody>{visibleRows.map(row => {
          const standardRequired = row.field.source === "builtin" && row.field.key === "name";
          return <tr key={row.id}>
            <td>
              <strong>{row.field.label || "Untitled field"}</strong>{row.field.required && <span className="muted"> *</span>}
              <small>{row.field.source === "builtin" ? "Standard field" : "Custom field"}{row.field.help_text ? ` · ${row.field.help_text}` : ""}</small>
            </td>
            <td>{row.section.label}</td>
            <td>{FIELD_TYPES[row.field.field_type]}</td>
            <td>{row.field.width === "full" ? "Full row" : "Half row"}</td>
            <td>{row.field.required || standardRequired ? "Yes" : "No"}</td>
            <td>{conditionText(row.field)}</td>
            <td className="cell-right">
              <div className="fb-actions">
                <Button variant="ghost" size="icon" title={`Move ${row.field.label} up`} aria-label={`Move ${row.field.label} up`} disabled={!editable || row.position === 0} onClick={() => moveField(row.section.id, row.position, -1)}><ArrowUp size={14} /></Button>
                <Button variant="ghost" size="icon" title={`Move ${row.field.label} down`} aria-label={`Move ${row.field.label} down`} disabled={!editable || row.position === row.section.fields.length - 1} onClick={() => moveField(row.section.id, row.position, 1)}><ArrowDown size={14} /></Button>
                <Button variant="outline" disabled={busy} onClick={() => openEdit(row)}><Pencil size={14} />{canManage ? "Edit" : "View"}</Button>
              </div>
            </td>
          </tr>;
        })}</tbody>
      </table> : <div className="empty-state"><h3>No fields found</h3><p className="muted">Try another section or search term.</p></div>}
    </section>

    {editTarget && <FieldDialog key={editTarget.key ?? identity(editTarget.field)} target={editTarget} schema={schema} disabled={!editable} onCancel={() => setEditTarget(null)} onSave={(field, sectionId) => saveField(editTarget, field, sectionId)} />}
    {sectionsOpen && <SectionsDialog sections={schema.sections} disabled={!editable} onChange={sections => change({ ...schema, sections })} onClose={() => setSectionsOpen(false)} />}
    {confirmation && <ConfirmDialog title={confirmation === "publish" ? "Publish lead form?" : "Discard draft changes?"} message={confirmation === "publish" ? `${schema.sections.length} sections and ${schema.fields.length} fields will become available to all authorized lead users. Existing answers will be preserved.` : "Restore the published layout. Unpublished changes will be lost."} confirmLabel={confirmation === "publish" ? "Publish form" : "Discard changes"} tone="primary" busy={busy} onCancel={() => setConfirmation(null)} onConfirm={() => void action(confirmation)} />}
  </div>;
}
