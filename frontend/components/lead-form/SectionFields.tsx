"use client";

import { type Answers, type FormSchema, identity, isSensitive, visible } from "@/lib/lead-form";
import FieldControl from "./FieldControl";
import "./lead-form.css";

export default function SectionFields({ schema, sectionId, values, onChange, pii = true, disabled = false, readOnly = false, statusRequired = [], detailLayout = false }: {
  schema: FormSchema; sectionId: string; values: Answers; onChange: (values: Answers) => void;
  pii?: boolean; disabled?: boolean; readOnly?: boolean; statusRequired?: string[]; detailLayout?: boolean;
}) {
  const section = schema.sections.find(item => item.id === sectionId);
  const fields = section?.fields.map(key => schema.fields.find(field => identity(field) === key)).filter(field => field && visible(field, schema, values));
  return <div className="schema-field-grid">{fields?.map(field => field && <FieldControl key={identity(field)} field={field} value={values[identity(field)]} onChange={value => onChange({ ...values, [identity(field)]: value })} disabled={disabled || !pii && isSensitive(field)} readOnly={readOnly || !pii && isSensitive(field)} required={field.required || field.source === "builtin" && field.key === "name" || statusRequired.includes(field.key)} detailLayout={detailLayout} />)}{!fields?.length && <p className="muted">No fields to display.</p>}</div>;
}