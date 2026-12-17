"use client";
import LeadForm from "@/components/lead-form/LeadCreateForm";
import Link from "next/link";
import { Suspense } from "react";
import Icon from "@/components/Icon";
import { Guard } from "@/components/Session";
import { Loading } from "@/components/Ui";
export default function NewLeadPage() {
  return <Guard permission="leads.view"><Guard permission="leads.create"><div className="page-header leads-header"><div><Link className="lead-back-link" href="/leads"><Icon name="chevronLeft" />Leads</Link><h1>New lead</h1></div></div><Suspense fallback={<Loading />}><LeadForm /></Suspense></Guard></Guard>;
}
