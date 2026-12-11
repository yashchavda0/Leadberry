import type { Lead } from "./crm";

export type FieldType =
  | "text"
  | "textarea"
  | "number"
  | "integer"
  | "email"
  | "phone"
  | "url"
  | "date"
  | "datetime"
  | "time"
  | "boolean"
  | "select"
  | "radio"
  | "multiselect"
  | "checkboxes";
export type Answer = string | number | boolean | string[] | null;
export type Answers = Record<string, Answer>;
export type Condition = {
  field: string;
  operator: "equals" | "not_equals" | "empty" | "not_empty";
  value: string | number | boolean | null;
};
export type FormField = {
  source: "builtin" | "custom";
  key: string;
  label: string;
  field_type: FieldType;
  options: string[];
  required: boolean;
  help_text: string;
  width: "half" | "full";
  minimum: number | null;
  maximum: number | null;
  max_length: number;
  visible_when: Condition | null;
};
export type FormSection = { id: string; label: string; fields: string[] };
export type FormSchema = { fields: FormField[]; sections: FormSection[] };
export type PublishedForm = { revision: number; definition: FormSchema };
export type FormDraft = {
  version: number;
  published_revision: number;
  definition: FormSchema;
};
export type FieldChange = {
  field_key: string;
  label: string;
  old_type: FieldType;
  new_type: FieldType;
  with_values: number;
  failing_count: number;
  failing: { lead_id: string; lead_name: string; value: unknown }[];
  removed_options: { option: string; count: number }[];
};
export type FieldChangePreview = {
  changes: FieldChange[];
  retiring: { field_key: string; label: string }[];
};
// A null replacement clears the value; a missing option is still unresolved.
export type OptionMappings = Record<string, Record<string, string | null>>;

export const FIELD_TYPES: Record<FieldType, string> = {
  text: "Short text",
  textarea: "Long text",
  number: "Decimal",
  integer: "Whole number",
  email: "Email",
  phone: "Phone",
  url: "Website",
  date: "Date",
  datetime: "Date & time",
  time: "Time",
  boolean: "Yes / no",
  select: "Dropdown",
  radio: "Radio buttons",
  multiselect: "Multi-select",
  checkboxes: "Checkbox group",
};
export const identity = (field: FormField) => `${field.source}:${field.key}`;
export const duplicateLabelFields = (fields: FormField[]) => {
  const names = new Map<string, string[]>();
  for (const field of fields) {
    const name = field.label.trim().toLocaleLowerCase();
    if (!name) continue;
    names.set(name, [...(names.get(name) || []), identity(field)]);
  }
  return [...names.entries()]
    .filter(([, identities]) => identities.length > 1)
    .map(([name]) => name);
};
export const isPinned = (key: string) =>
  ["builtin:name", "builtin:phone", "builtin:email"].includes(key);
export const isSensitive = (field: FormField) =>
  field.source === "custom" ||
  ["phone", "email", "address", "enquiry"].includes(field.key);
export const hasAnswer = (value: Answer | undefined) =>
  value !== null &&
  value !== undefined &&
  (typeof value === "string"
    ? Boolean(value.trim())
    : Array.isArray(value)
      ? value.length > 0
      : true);
export const equalAnswer = (
  first: Answer | undefined,
  second: Answer | undefined,
) => JSON.stringify(first ?? null) === JSON.stringify(second ?? null);

export function visible(
  field: FormField,
  schema: FormSchema,
  values: Answers,
): boolean {
  const condition = field.visible_when;
  if (!condition) return true;
  const dependency = schema.fields.find(
    (item) => identity(item) === condition.field,
  );
  if (!dependency || !visible(dependency, schema, values)) return false;
  const value = values[condition.field] ?? null;
  if (condition.operator === "empty") return !hasAnswer(value);
  if (condition.operator === "not_empty") return hasAnswer(value);
  return condition.operator === "equals"
    ? value === condition.value
    : value !== condition.value;
}

export function leadAnswers(lead?: Lead): Answers {
  if (!lead) return {};
  const standard = [
    "name",
    "company",
    "phone",
    "email",
    "city",
    "state",
    "address",
    "product",
    "enquiry",
    "tags",
  ] as const;
  return {
    ...Object.fromEntries(
      standard.map((key) => [
        `builtin:${key}`,
        key === "tags" ? lead.tags.join(", ") : (lead[key] ?? ""),
      ]),
    ),
    ...Object.fromEntries(
      Object.entries(lead.custom_fields).map(([key, value]) => [
        `custom:${key}`,
        value,
      ]),
    ),
  };
}

export function answerPayload(values: Answers, pii: boolean, lead?: Lead) {
  const stringValue = (key: string) =>
    String(values[`builtin:${key}`] ?? "").trim();
  const tags = [
    ...new Set(
      stringValue("tags")
        .split(",")
        .map((item) => item.trim())
        .filter(Boolean),
    ),
  ];
  if (!stringValue("name")) throw new Error("Enter a lead name.");
  if (tags.length > 20 || tags.some((tag) => tag.length > 50))
    throw new Error("Use up to 20 tags of no more than 50 characters.");
  const custom: Lead["custom_fields"] = pii ? { ...lead?.custom_fields } : {};
  if (pii)
    for (const [key, value] of Object.entries(values)) {
      if (!key.startsWith("custom:")) continue;
      if (!hasAnswer(value)) delete custom[key.slice(7)];
      else
        custom[key.slice(7)] = Array.isArray(value)
          ? value.join(",")
          : typeof value === "string"
            ? value.trim()
            : value;
    }
  return {
    name: stringValue("name"),
    company: stringValue("company"),
    city: stringValue("city"),
    state: stringValue("state"),
    product: stringValue("product"),
    tags,
    custom_fields: custom,
    phone: pii ? stringValue("phone") : "",
    email: pii ? stringValue("email") || null : null,
    address: pii ? stringValue("address") : "",
    enquiry: pii ? stringValue("enquiry") : "",
  };
}

export function validateForm(
  schema: FormSchema,
  values: Answers,
  pii: boolean,
  sectionId?: string,
  statusRequired: string[] = [],
) {
  for (const section of schema.sections) {
    if (sectionId && section.id !== sectionId) continue;
    for (const key of section.fields) {
      const field = schema.fields.find((item) => identity(item) === key);
      if (!field || !visible(field, schema, values)) continue;
      const required =
        field.required ||
        (field.source === "builtin" && field.key === "name") ||
        statusRequired.includes(field.key);
      if (required && !hasAnswer(values[key]))
        return {
          section: section.id,
          field: key,
          message: `${field.label} is required.${isSensitive(field) && !pii ? " Contact-data permission is needed." : ""}`,
        };
    }
  }
  return null;
}
