"use client";

import { useState } from "react";
import { crm, errorMessage, formatDate, type Lead, type LeadCustomField } from "@/lib/crm";
import { useNotify } from "./Notifications";
import { Field } from "./Ui";
import { Button } from "./ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "./ui/tabs";

type FieldName = "name" | "company" | "phone" | "email" | "city" | "state" | "address" | "product" | "enquiry" | "tags";
type Draft = { values: Record<FieldName, string>; custom: Record<string, string> };

const fields: { name: FieldName; label: string; sensitive?: boolean; multiline?: boolean }[] = [
  { name: "name", label: "Name" },
  { name: "company", label: "Company" },
  { name: "phone", label: "Phone", sensitive: true },
  { name: "email", label: "Email", sensitive: true },
  { name: "city", label: "City" },
  { name: "state", label: "State" },
  { name: "address", label: "Address", sensitive: true, multiline: true },
  { name: "product", label: "Product / service" },
  { name: "enquiry", label: "Enquiry", sensitive: true, multiline: true },
  { name: "tags", label: "Tags" },
];

function initialDraft(lead: Lead, customFields: LeadCustomField[]): Draft {
  return {
    values: {
      name: lead.name, company: lead.company || "", phone: lead.phone || "", email: lead.email || "",
      city: lead.city || "", state: lead.state || "", address: lead.address || "", product: lead.product || "",
      enquiry: lead.enquiry || "", tags: lead.tags.join(", "),
    },
    custom: Object.fromEntries(customFields.map(field => [field.field_key, String(lead.custom_fields[field.field_key] ?? "")])),
  };
}

export default function LeadDetailsEditor({ lead, customFields, onSaved }: { lead: Lead; customFields: LeadCustomField[]; onSaved: () => void }) {
  const [initial] = useState(() => initialDraft(lead, customFields));
  const [draft, setDraft] = useState(initial);
  const [section, setSection] = useState("lead");
  const [busy, setBusy] = useState(false);
  const notify = useNotify();
  const dirty = JSON.stringify(draft) !== JSON.stringify(initial);
  const pii = !lead.pii_redacted;

  function update(name: FieldName, value: string) {
    setDraft(current => ({ ...current, values: { ...current.values, [name]: value } }));
  }

  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!dirty || busy) return;
    setBusy(true);
    let saved = false;
    try {
      const values = draft.values;
      const tags = [...new Set(values.tags.split(",").map(tag => tag.trim()).filter(Boolean))];
      if (!values.name.trim()) throw new Error("Enter a lead name.");
      if (tags.length > 20 || tags.some(tag => tag.length > 50)) throw new Error("Use up to 20 tags, each no longer than 50 characters.");
      const custom: Record<string, string | number | boolean | null> = pii ? { ...lead.custom_fields } : {};
      if (pii) for (const field of customFields) {
        const value = draft.custom[field.field_key].trim();
        if (!value) delete custom[field.field_key];
        else if (field.field_type === "boolean") custom[field.field_key] = value === "true";
        else if (field.field_type === "number") {
          const number = Number(value);
          if (!Number.isFinite(number)) throw new Error(`${field.label} must be a valid number.`);
          custom[field.field_key] = number;
        } else custom[field.field_key] = value;
      }
      await crm(`/leads/${encodeURIComponent(lead.id)}`, {
        method: "PUT",
        body: JSON.stringify({
          name: values.name.trim(), company: values.company.trim(), city: values.city.trim(), state: values.state.trim(), product: values.product.trim(),
          phone: pii ? values.phone.trim() : "", email: pii ? values.email.trim() || null : null,
          address: pii ? values.address.trim() : "", enquiry: pii ? values.enquiry.trim() : "",
          source_provider: lead.source_provider, status_id: lead.status_id, assigned_membership_id: lead.assigned_membership_id,
          team_id: lead.team_id, tags, custom_fields: custom, next_follow_up_at: lead.next_follow_up_at, row_version: lead.row_version,
        }),
      });
      saved = true;
      notify.success("Lead updated.");
      onSaved();
    } catch (error) {
      notify.error(errorMessage(error), { title: "Lead could not be saved" });
    } finally {
      if (!saved) setBusy(false);
    }
  }

  function standardField(field: typeof fields[number]) {
    const value = draft.values[field.name];
    const common = { name: field.name, value, disabled: busy, onChange: (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => update(field.name, event.target.value) };
    return <Field key={field.name} label={field.label}>
      {field.multiline ? <textarea {...common} className="input" rows={3} maxLength={field.name === "enquiry" ? 10000 : 1000} /> :
        <input {...common} className="input" type={field.name === "email" ? "email" : field.name === "phone" ? "tel" : "text"} required={field.name === "name"} maxLength={field.name === "email" ? 320 : field.name === "phone" ? 40 : field.name === "city" || field.name === "state" ? 100 : field.name === "tags" ? 1039 : 200} />}
    </Field>;
  }

  function customField(field: LeadCustomField) {
    const value = draft.custom[field.field_key];
    const onChange = (event: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setDraft(current => ({ ...current, custom: { ...current.custom, [field.field_key]: event.target.value } }));
    return <Field key={field.field_key} label={field.label}>
      {field.field_type === "boolean" || field.field_type === "select" ? <select className="input" value={value} onChange={onChange} disabled={busy}>
        <option value="">Not provided</option>
        {field.field_type === "boolean" ? <><option value="true">Yes</option><option value="false">No</option></> : field.options.map(option => <option key={option} value={option}>{option}</option>)}
      </select> : <input className="input" type={field.field_type === "number" ? "number" : "text"} step={field.field_type === "number" ? "any" : undefined} value={value} onChange={onChange} disabled={busy} maxLength={field.field_type === "text" ? 1000 : undefined} />}
    </Field>;
  }

  const visible = fields.filter(field => pii || !field.sensitive);
  const filled = visible.filter(field => field.name === "name" || initial.values[field.name].trim());
  const missing = visible.filter(field => field.name !== "name" && !initial.values[field.name].trim());
  const filledCustom = pii ? customFields.filter(field => initial.custom[field.field_key] !== "") : [];
  const missingCustom = pii ? customFields.filter(field => initial.custom[field.field_key] === "") : [];

  return <form className="lead-details-editor" onSubmit={save}>
    <Tabs value={section} onValueChange={setSection} className="lead-detail-subtabs-root">
      <div className="lead-details-editor-toolbar"><TabsList aria-label="Lead detail sections" className="lead-detail-subtabs"><TabsTrigger value="lead">Lead Details</TabsTrigger><TabsTrigger value="additional">Additional Details</TabsTrigger></TabsList>
        <Button type="submit" size="sm" disabled={!dirty || busy}>{busy ? "Saving..." : "Save changes"}</Button>
      </div>
      <TabsContent value="lead" className="lead-detail-subcontent"><div className="lead-details-fields">{filled.map(standardField)}{filledCustom.map(customField)}</div>
        <dl className="lead-details-meta"><div><dt>Status</dt><dd>{lead.status}</dd></div><div><dt>Lead owner</dt><dd>{lead.assignee || "Unassigned"}</dd></div><div><dt>Team</dt><dd>{lead.team_name || "-"}</dd></div><div><dt>Next follow-up</dt><dd>{formatDate(lead.next_follow_up_at)}</dd></div><div><dt>Source</dt><dd>{lead.source_account_name || lead.source_provider}</dd></div><div><dt>Received</dt><dd>{formatDate(lead.received_at)}</dd></div><div><dt>Last updated</dt><dd>{formatDate(lead.updated_at)}</dd></div></dl>
      </TabsContent>
      <TabsContent value="additional" className="lead-detail-subcontent"><div className="lead-details-fields">{missing.map(standardField)}{missingCustom.map(customField)}</div>
        {!missing.length && !missingCustom.length && <p className="muted">No additional details to complete.</p>}
        {!pii && <p className="muted">Contact details and custom fields are restricted.</p>}
      </TabsContent>
    </Tabs>
  </form>;
}