"use client";

import { useState } from "react";
import { crm, errorMessage, formatDate, type Lead, type LeadCustomField } from "@/lib/crm";
import { useNotify } from "./Notifications";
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
    const common = { name: field.name, "aria-label": field.label, value, disabled: busy, placeholder: "-", onChange: (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => update(field.name, event.target.value) };
    return <tr key={field.name}><th scope="row">{field.label}</th><td className="lead-attribute-editable">
      {field.multiline ? <textarea {...common} className="lead-attribute-input" rows={3} maxLength={field.name === "enquiry" ? 10000 : 1000} /> :
        <input {...common} className="lead-attribute-input" type={field.name === "email" ? "email" : field.name === "phone" ? "tel" : "text"} required={field.name === "name"} maxLength={field.name === "email" ? 320 : field.name === "phone" ? 40 : field.name === "city" || field.name === "state" ? 100 : field.name === "tags" ? 1039 : 200} />}
    </td></tr>;
  }

  function customField(field: LeadCustomField) {
    const value = draft.custom[field.field_key];
    const onChange = (event: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setDraft(current => ({ ...current, custom: { ...current.custom, [field.field_key]: event.target.value } }));
    return <tr key={field.field_key}><th scope="row">{field.label}</th><td className="lead-attribute-editable">
      {field.field_type === "boolean" || field.field_type === "select" ? <select className="lead-attribute-input" aria-label={field.label} value={value} onChange={onChange} disabled={busy}>
        <option value="">Not provided</option>
        {field.field_type === "boolean" ? <><option value="true">Yes</option><option value="false">No</option></> : field.options.map(option => <option key={option} value={option}>{option}</option>)}
      </select> : <input className="lead-attribute-input" aria-label={field.label} placeholder="-" type={field.field_type === "number" ? "number" : "text"} step={field.field_type === "number" ? "any" : undefined} value={value} onChange={onChange} disabled={busy} maxLength={field.field_type === "text" ? 1000 : undefined} />}
    </td></tr>;
  }

  const visible = fields.filter(field => pii || !field.sensitive);
  const filled = visible.filter(field => field.name === "name" || initial.values[field.name].trim());
  const missing = visible.filter(field => field.name !== "name" && !initial.values[field.name].trim());
  const filledCustom = pii ? customFields.filter(field => initial.custom[field.field_key] !== "") : [];
  const missingCustom = pii ? customFields.filter(field => initial.custom[field.field_key] === "") : [];
  const contactNames: FieldName[] = ["name", "company", "phone", "email", "city", "state", "address"];

  return <form className="lead-details-editor" onSubmit={save}>
    <Tabs value={section} onValueChange={setSection} className="lead-detail-subtabs-root">
      <div className="lead-details-editor-toolbar"><TabsList aria-label="Lead detail sections" className="lead-detail-subtabs"><TabsTrigger value="lead">Lead Details</TabsTrigger><TabsTrigger value="additional">Additional Details</TabsTrigger></TabsList>
        <Button type="submit" size="sm" disabled={!dirty || busy}>{busy ? "Saving..." : "Save changes"}</Button>
      </div>
      <TabsContent value="lead" className="lead-detail-subcontent"><div className="lead-attribute-columns">
        <AttributeTable title="Contact details">{filled.filter(field => contactNames.includes(field.name)).map(standardField)}{!pii && ["Email", "Phone", "Address"].map(label => <tr key={label}><th scope="row">{label}</th><td>Restricted</td></tr>)}</AttributeTable>
        <AttributeTable title="Lead details">{filled.filter(field => !contactNames.includes(field.name)).map(standardField)}{filledCustom.map(customField)}
          {[["Status", lead.status], ["Lead owner", lead.assignee || "Unassigned"], ["Team", lead.team_name || "-"], ["Next follow-up", formatDate(lead.next_follow_up_at)], ["Source", lead.source_account_name || lead.source_provider], ["Received", formatDate(lead.received_at)], ["Last updated", formatDate(lead.updated_at)]].map(([label, value]) => <tr key={label}><th scope="row">{label}</th><td>{value}</td></tr>)}
        </AttributeTable>
      </div>
      </TabsContent>
      <TabsContent value="additional" className="lead-detail-subcontent"><div className="lead-attribute-columns">
        <AttributeTable title="Additional details">{missing.length ? missing.map(standardField) : <tr><td className="lead-attribute-empty" colSpan={2}>No additional details to complete.</td></tr>}</AttributeTable>
        <AttributeTable title="Custom fields">{missingCustom.length ? missingCustom.map(customField) : <tr><td className="lead-attribute-empty" colSpan={2}>{pii ? "No additional custom fields." : "Restricted by contact permission."}</td></tr>}</AttributeTable>
      </div>
      </TabsContent>
    </Tabs>
  </form>;
}

function AttributeTable({ title, children }: { title: string; children: React.ReactNode }) {
  return <div className="lead-attribute-table-wrap"><table className="lead-attribute-table">
    <thead><tr><th className="lead-attribute-title" colSpan={2}>{title}</th></tr><tr className="lead-attribute-columns-head"><th scope="col">Parameter</th><th scope="col">Value</th></tr></thead>
    <tbody>{children}</tbody>
  </table></div>;
}