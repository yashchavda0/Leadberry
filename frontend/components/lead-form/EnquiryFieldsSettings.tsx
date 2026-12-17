"use client";

import { useState } from "react";
import { Save } from "lucide-react";
import { crm, errorMessage } from "@/lib/crm";
import { useResource } from "@/lib/hooks";
import type { FormField } from "@/lib/lead-form";
import { useNotify } from "@/components/Notifications";
import { ErrorNotice, Loading } from "@/components/Ui";
import { Button } from "@/components/ui/button";

type Settings = { fields: FormField[]; selected: string[] };

export default function EnquiryFieldsSettings({ teamId, editable }: { teamId: string; editable: boolean }) {
  const path = `/lead-form/enquiry-fields${teamId ? `?team_id=${encodeURIComponent(teamId)}` : ""}`;
  const resource = useResource<Settings>(path);
  return <section className="form-scope-panel" aria-labelledby="enquiry-fields-heading">
    <h2 id="enquiry-fields-heading">Repeated enquiry fields</h2>
    <ErrorNotice error={resource.error} onRetry={resource.reload} what="enquiry fields" />
    {resource.loading ? <Loading /> : resource.data && <FieldSelection key={teamId} data={resource.data} path={path} editable={editable} />}
  </section>;
}

function FieldSelection({ data, path, editable }: { data: Settings; path: string; editable: boolean }) {
  const [selected, setSelected] = useState(data.selected);
  const [busy, setBusy] = useState(false);
  const notify = useNotify();
  async function save() {
    setBusy(true);
    try {
      const available = new Set(data.fields.map(field => field.key));
      const result = await crm<{ selected: string[] }>(path, { method: "PUT", body: JSON.stringify({ fields: selected.filter(key => available.has(key)) }) });
      setSelected(result.selected);
      notify.success("Repeated enquiry fields updated.");
    } catch (error) { notify.error(errorMessage(error), { title: "Enquiry fields could not be saved" }); }
    finally { setBusy(false); }
  }
  return <div>
    {data.fields.length ? <div className="form-grid">{data.fields.map(field => <label key={field.key}><input type="checkbox" checked={selected.includes(field.key)} disabled={!editable || busy} onChange={event => setSelected(keys => event.target.checked ? [...keys, field.key] : keys.filter(key => key !== field.key))} /> {field.label}</label>)}</div> : <p className="muted">No published custom fields.</p>}
    {selected.some(key => !data.fields.some(field => field.key === key)) && <p className="muted">Some previously selected fields are no longer available.</p>}
    {editable && <Button type="button" variant="outline" disabled={busy} onClick={() => void save()}><Save size={16} />{busy ? "Saving..." : "Save fields"}</Button>}
  </div>;
}