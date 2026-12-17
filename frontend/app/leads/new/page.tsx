"use client";
import LeadForm from "@/components/lead-form/LeadCreateForm";
import { Guard } from "@/components/Session";
export default function NewLeadPage() {
  return <Guard permission="leads.view"><Guard permission="leads.create"><LeadForm /></Guard></Guard>;
}
