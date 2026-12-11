"use client";

import { useEffect, useRef, useState } from "react";
import { DndContext, KeyboardSensor, PointerSensor, closestCenter, useSensor, useSensors, type DragEndEvent } from "@dnd-kit/core";
import { SortableContext, arrayMove, sortableKeyboardCoordinates, verticalListSortingStrategy } from "@dnd-kit/sortable";
import { ArrowDown, ArrowUp, Eye, Layers, Monitor, Plus, Redo2, Save, Smartphone, Trash2, Undo2, Upload } from "lucide-react";
import { crm, errorMessage } from "@/lib/crm";
import { type Answers, duplicateLabelFields, FIELD_TYPES, type FieldChangePreview, type FormDraft, type FormField, type FormSchema, identity, isPinned, type OptionMappings } from "@/lib/lead-form";
import { useSession } from "@/components/Session";
import { useNotify } from "@/components/Notifications";
import ConfirmDialog from "@/components/ConfirmDialog";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import FieldInspector from "./FieldInspector";
import FieldChangesDialog from "./FieldChangesDialog";
import SortableItem from "./SortableItem";
import SectionFields from "./SectionFields";

export default function FormBuilder({ initial }: { initial: FormDraft }) {
  const { can } = useSession();
  const notify = useNotify();
  const [history, setHistory] = useState<FormSchema[]>([initial.definition]);
  const [cursor, setCursor] = useState(0);
  const schema = history[cursor];
  const [version, setVersion] = useState(initial.version);
  const [revision, setRevision] = useState(initial.published_revision);
  const [saved, setSaved] = useState(JSON.stringify(initial.definition));
  const [selectedSection, setSelectedSection] = useState("lead");
  const [selectedField, setSelectedField] = useState("");
  const [rightWidth, setRightWidth] = useState(300);
  const workspaceRef = useRef<HTMLDivElement>(null);
  const [newSection, setNewSection] = useState("");
  const [preview, setPreview] = useState(false);
  const [mobile, setMobile] = useState(false);
  const [previewValues, setPreviewValues] = useState<Answers>({});
  const [busy, setBusy] = useState(false);
  const [confirmation, setConfirmation] = useState<"publish" | "discard" | null>(null);
  const [review, setReview] = useState<FieldChangePreview | null>(null);
  const [mappings, setMappings] = useState<OptionMappings>({});
  const editable = can("settings.manage") && !busy;
  const dirty = JSON.stringify(schema) !== saved;
  const section = schema.sections.find(item => item.id === selectedSection) || schema.sections[0];
  const field = schema.fields.find(item => identity(item) === selectedField);
  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 8 } }), useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }));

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
  function updateField(next: FormField) {
    const fields = schema.fields.map(item => identity(item) === identity(next) ? next : item);
    const duplicates = duplicateLabelFields(fields);
    if (duplicates.length) {
      notify.warning(`Field name "${duplicates[0]}" is already in use. Use a unique name.`);
      return;
    }
    change({ ...schema, fields });
  }
  function retireField(target: FormField) {
    const dependent = schema.fields.find(item => item.visible_when?.field === identity(target));
    if (dependent) return notify.warning(`"${dependent.label}" is shown based on this field. Remove that rule first.`);
    change({ fields: schema.fields.filter(item => identity(item) !== identity(target)), sections: schema.sections.map(item => ({ ...item, fields: item.fields.filter(key => key !== identity(target)) })) });
    setSelectedField("");
    notify.info("Field retired in this draft. Publish to hide it; existing lead values are kept.");
  }
  function moveField(key: string, destination: string, target?: string) {
    if (isPinned(key) && destination !== "lead") return;
    const sections = schema.sections.map(item => ({ ...item, fields: item.fields.filter(itemKey => itemKey !== key) }));
    const destinationSection = sections.find(item => item.id === destination);
    if (!destinationSection) return;
    const index = target ? destinationSection.fields.indexOf(target) : -1;
    destinationSection.fields.splice(index < 0 ? destinationSection.fields.length : index, 0, key);
    change({ ...schema, sections }); setSelectedSection(destination); setSelectedField(key);
  }
  function dropped(event: DragEndEvent) {
    if (!event.over || event.active.id === event.over.id) return;
    const from = String(event.active.id), to = String(event.over.id);
    if (from.startsWith("section:")) {
      if (!to.startsWith("section:") || from === "section:lead" || to === "section:lead") return;
      change({ ...schema, sections: arrayMove(schema.sections, schema.sections.findIndex(item => `section:${item.id}` === from), schema.sections.findIndex(item => `section:${item.id}` === to)) });
    } else {
      const source = schema.sections.find(item => item.fields.includes(from));
      const destination = schema.sections.find(item => `section:${item.id}` === to || item.fields.includes(to));
      if (source && destination && source.id === destination.id && !to.startsWith("section:")) {
        change({ ...schema, sections: schema.sections.map(item => item.id === source.id ? { ...item, fields: arrayMove(item.fields, item.fields.indexOf(from), item.fields.indexOf(to)) } : item) });
      } else if (destination) moveField(from, destination.id, to);
    }
  }
  function addSection() {
    if (!newSection.trim()) return;
    if (schema.sections.length >= 31) return notify.warning("You can add up to 30 sections.");
    const id = `section_${crypto.randomUUID().replaceAll("-", "")}`;
    change({ ...schema, sections: [...schema.sections, { id, label: newSection.trim(), fields: [] }] });
    setSelectedSection(id); setSelectedField(""); setNewSection("");
  }
  function addField() {
    if (schema.fields.filter(item => item.source === "custom").length >= 200) return notify.warning("You can add up to 200 custom fields.");
    const key = `field_${crypto.randomUUID().replaceAll("-", "")}`;
    const existingNames = new Set(schema.fields.map(item => item.label.trim().toLocaleLowerCase()));
    let label = "Untitled field";
    let suffix = 2;
    while (existingNames.has(label.toLocaleLowerCase())) label = `Untitled field ${suffix++}`;
    const field: FormField = { source: "custom", key, label, field_type: "text", options: [], required: false, help_text: "", width: "half", minimum: null, maximum: null, max_length: 1000, visible_when: null };
    change({ ...schema, fields: [...schema.fields, field], sections: schema.sections.map(item => item.id === section.id ? { ...item, fields: [...item.fields, identity(field)] } : item) });
    setSelectedField(identity(field));
  }
  function resizePane(event: React.PointerEvent<HTMLDivElement>) {
    if (preview || window.innerWidth <= 1100) return;
    event.preventDefault();
    const startX = event.clientX;
    const startWidth = rightWidth;
    function move(pointerEvent: PointerEvent) {
      const workspaceWidth = workspaceRef.current?.getBoundingClientRect().width || window.innerWidth;
      const next = startWidth - (pointerEvent.clientX - startX);
      setRightWidth(Math.max(220, Math.min(Math.floor(workspaceWidth * 0.38), next)));
    }
    function stop() {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", stop);
    }
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", stop);
  }
  function resizeWithKeyboard(event: React.KeyboardEvent<HTMLDivElement>) {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    const delta = event.key === "ArrowRight" ? 10 : -10;
    setRightWidth(width => Math.max(220, Math.min(420, width - delta)));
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
  async function previewChanges(option_mappings: OptionMappings) {
    return crm<FieldChangePreview>("/lead-form/field-changes/preview", { method: "POST", body: JSON.stringify({ option_mappings }) });
  }
  async function startPublish() {
    setBusy(true);
    try {
      if (dirty || !version) await saveDraft();
      const result = await previewChanges({});
      setMappings({});
      if (result.changes.length || result.retiring.length) setReview(result); else setConfirmation("publish");
    } catch (failure) { notify.error(errorMessage(failure), { title: "Form could not be checked" }); }
    finally { setBusy(false); }
  }
  async function remap(next: OptionMappings) {
    setMappings(next); setBusy(true);
    try { setReview(await previewChanges(next)); }
    catch (failure) { notify.error(errorMessage(failure), { title: "Form could not be checked" }); }
    finally { setBusy(false); }
  }
  async function action(type: "save" | "publish" | "discard") {
    setBusy(true);
    try {
      if (type === "discard") {
        if (version) await crm("/lead-form/discard", { method: "POST", body: JSON.stringify({ version }) });
        const latest = await crm<FormDraft>("/lead-form/draft");
        setHistory([latest.definition]); setCursor(0); setSaved(JSON.stringify(latest.definition)); setVersion(latest.version); setSelectedSection("lead"); setSelectedField("");
      } else {
        const savedVersion = dirty || !version ? await saveDraft() : version;
        if (type === "publish") {
          const result = await crm<{ version: number; revision: number }>("/lead-form/publish", { method: "POST", body: JSON.stringify({ version: savedVersion, option_mappings: mappings, retire: review?.retiring.map(item => item.field_key) ?? [] }) });
          setVersion(result.version); setRevision(result.revision); setReview(null); setMappings({});
        }
      }
      setConfirmation(null); notify.success(type === "publish" ? "Lead form published." : type === "discard" ? "Published layout restored." : "Draft saved.");
    } catch (failure) { notify.error(errorMessage(failure), { title: "Form could not be saved" }); }
    finally { setBusy(false); }
  }
  return <div className="form-builder">
    <header className="form-builder-toolbar"><div><h1>Lead form</h1><Badge variant="outline">{dirty ? "Unsaved changes" : "Draft saved"}</Badge><span className="small muted">Live revision {revision}</span></div><div className="actions">
      <Button variant="ghost" size="icon" title="Undo" aria-label="Undo" disabled={!editable || cursor === 0} onClick={() => setCursor(cursor - 1)}><Undo2 size={16} /></Button><Button variant="ghost" size="icon" title="Redo" aria-label="Redo" disabled={!editable || cursor === history.length - 1} onClick={() => setCursor(cursor + 1)}><Redo2 size={16} /></Button>
      <Button variant="outline" onClick={() => setPreview(!preview)} aria-pressed={preview}><Eye size={16} />Preview</Button>
      {can("settings.manage") && <><Button variant="outline" disabled={!editable || !dirty && Boolean(version)} onClick={() => void action("save")}><Save size={16} />Save draft</Button><Button disabled={!editable} onClick={() => void startPublish()}><Upload size={16} />Publish</Button></>}
    </div></header>
    {confirmation && <ConfirmDialog title={confirmation === "publish" ? "Publish lead form?" : "Discard draft changes?"} message={confirmation === "publish" ? `${schema.sections.length} sections and ${schema.fields.length} fields will become available to all authorized lead users. Existing answers will be preserved.` : "Restore the published layout. Unpublished changes will be lost."} confirmLabel={confirmation === "publish" ? "Publish form" : "Discard changes"} tone="primary" busy={busy} onCancel={() => setConfirmation(null)} onConfirm={() => void action(confirmation)} />}
    {review && <FieldChangesDialog review={review} schema={schema} mappings={mappings} busy={busy} onRemap={mapped => void remap(mapped)} onConfirm={() => void action("publish")} onCancel={() => setReview(null)} />}
    <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={dropped}>
      <div ref={workspaceRef} className={`form-builder-workspace${preview ? " is-preview" : ""}${field ? " has-selected-field" : ""}`} style={preview ? undefined : { "--builder-right": `${rightWidth}px` } as React.CSSProperties}>
        <nav className="form-builder-sections" aria-label="Form sections"><h2><Layers size={16} />Sections</h2>
          <SortableContext items={schema.sections.map(item => `section:${item.id}`)} strategy={verticalListSortingStrategy}>{schema.sections.map((item, index) => <SortableItem key={item.id} id={`section:${item.id}`} label={item.label} disabled={!editable || preview || item.id === "lead"} className={section.id === item.id ? "is-selected" : ""}>
            <button type="button" className="builder-section-select" aria-current={section.id === item.id ? "true" : undefined} onClick={() => { setSelectedSection(item.id); setSelectedField(""); }}><span>{item.label}</span><small>{item.fields.length}</small></button>
            {!preview && editable && index > 1 && <Button variant="ghost" size="icon" title={`Move ${item.label} up`} aria-label={`Move ${item.label} up`} onClick={() => change({ ...schema, sections: arrayMove(schema.sections, index, index - 1) })}><ArrowUp size={14} /></Button>}
          </SortableItem>)}</SortableContext>
          {!preview && can("settings.manage") && <form className="builder-add-section" onSubmit={event => { event.preventDefault(); addSection(); }}><input className="input" aria-label="New section name" placeholder="Section name" value={newSection} onChange={event => setNewSection(event.target.value)} maxLength={80} disabled={!editable} /><Button variant="outline" type="submit" disabled={!editable || !newSection.trim()}><Plus size={16} />Add section</Button></form>}
          {can("settings.manage") && !preview && <Button variant="ghost" disabled={!editable} onClick={() => setConfirmation("discard")}>Discard draft</Button>}
        </nav>
        <main className="form-builder-canvas">
          {preview ? <><div className="builder-preview-toolbar"><h2>{section.label}</h2><div className="actions"><Button variant={mobile ? "ghost" : "secondary"} size="icon" aria-label="Desktop preview" title="Desktop preview" onClick={() => setMobile(false)}><Monitor size={16} /></Button><Button variant={mobile ? "secondary" : "ghost"} size="icon" aria-label="Mobile preview" title="Mobile preview" onClick={() => setMobile(true)}><Smartphone size={16} /></Button></div></div><div className={mobile ? "builder-preview is-mobile" : "builder-preview"}><SectionFields schema={schema} sectionId={section.id} values={previewValues} onChange={setPreviewValues} /></div></> : <>
            <div className="builder-canvas-heading"><input className="builder-section-name" aria-label="Section name" value={section.label} maxLength={80} disabled={!editable} onChange={event => change({ ...schema, sections: schema.sections.map(item => item.id === section.id ? { ...item, label: event.target.value } : item) })} />
              {section.id !== "lead" && <Button variant="ghost" size="icon" title="Remove empty section" aria-label="Remove empty section" disabled={!editable || section.fields.length > 0} onClick={() => { change({ ...schema, sections: schema.sections.filter(item => item.id !== section.id) }); setSelectedSection("lead"); }}><Trash2 size={16} /></Button>}
            </div>
            <SortableContext items={section.fields} strategy={verticalListSortingStrategy}><div className="builder-field-list">{section.fields.map((key, index) => {
              const field = schema.fields.find(item => identity(item) === key);
              if (!field) return null;
              return <SortableItem key={key} id={key} label={field.label} disabled={!editable} className={`builder-field${selectedField === key ? " is-selected" : ""}`}>
                <button type="button" className="builder-field-select" onClick={() => setSelectedField(key)}><strong>{field.label || "Untitled field"}{field.required ? " *" : ""}</strong><span>{field.source === "builtin" ? "Standard field" : FIELD_TYPES[field.field_type]}{isPinned(key) ? " · Pinned" : ""}</span></button>
                <div className="builder-field-actions"><Button variant="ghost" size="icon" title={`Move ${field.label} up`} aria-label={`Move ${field.label} up`} disabled={!editable || index === 0} onClick={() => change({ ...schema, sections: schema.sections.map(item => item.id === section.id ? { ...item, fields: arrayMove(item.fields, index, index - 1) } : item) })}><ArrowUp size={14} /></Button><Button variant="ghost" size="icon" title={`Move ${field.label} down`} aria-label={`Move ${field.label} down`} disabled={!editable || index === section.fields.length - 1} onClick={() => change({ ...schema, sections: schema.sections.map(item => item.id === section.id ? { ...item, fields: arrayMove(item.fields, index, index + 1) } : item) })}><ArrowDown size={14} /></Button>
                  <select className="select" aria-label={`Section for ${field.label}`} value={section.id} disabled={!editable || isPinned(key)} onChange={event => moveField(key, event.target.value)}>{schema.sections.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}</select>
                </div>
              </SortableItem>;
            })}</div></SortableContext>
            {can("settings.manage") && <div className="builder-add-field"><Button variant="outline" disabled={!editable} onClick={addField}><Plus size={16} />Add field</Button></div>}
          </>}
        </main>
        {!preview && <div className="form-builder-resizer form-builder-resizer-right" role="separator" aria-label="Resize field canvas and field settings" aria-orientation="vertical" tabIndex={0} onPointerDown={resizePane} onKeyDown={resizeWithKeyboard} />}
        {!preview && (field ? <FieldInspector field={field} schema={schema} onChange={updateField} onRetire={retireField} disabled={!editable} /> : <aside className="form-builder-inspector"><h2>Field settings</h2><span className="small muted">No field selected</span></aside>)}
      </div>
    </DndContext>
  </div>;
}