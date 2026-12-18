"use client";
import LeadForm from "@/components/lead-form/LeadCreateForm";
import { Suspense } from "react";
import { Guard } from "@/components/Session";
import { Loading } from "@/components/Ui";
export default function NewLeadPage() {
  return <Guard permission="leads.view"><Guard permission="leads.create"><Suspense fallback={<Loading />}><LeadForm /></Suspense></Guard></Guard>;
}
