"use client";

import { Guard } from "@/components/Session";
import { ErrorNotice, Loading } from "@/components/Ui";
import FormBuilder from "@/components/lead-form/FormBuilder";
import { useResource } from "@/lib/hooks";
import type { FormDraft } from "@/lib/lead-form";

export default function LeadFieldsPage() {
  return <Guard permission="settings.view"><LeadFields /></Guard>;
}

function LeadFields() {
  const draft = useResource<FormDraft>("/lead-form/draft");
  return <>
    <ErrorNotice error={draft.error} onRetry={draft.reload} what="lead form" />
    {draft.loading ? <Loading /> : draft.data && <FormBuilder key={draft.data.version} initial={draft.data} />}
  </>;
}
