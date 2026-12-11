"use client";

import { useState } from "react";
import Icon from "@/components/Icon";
import { useNotify } from "@/components/Notifications";
import { useSession } from "@/components/Session";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { download, errorMessage } from "@/lib/crm";

export default function LeadExport({ leadId }: { leadId: string }) {
  const { can } = useSession();
  const notify = useNotify();
  const [busy, setBusy] = useState(false);
  if (!can("leads.view") || !can("leads.download")) return null;

  async function exportLead(format: "pdf" | "xlsx") {
    setBusy(true);
    try {
      const name = await download(`/leads/${encodeURIComponent(leadId)}/export?format=${format}`, `lead-${leadId}.${format}`);
      notify.success(`${name} downloaded.`);
    } catch (error) {
      notify.error(errorMessage(error), { title: "Lead could not be downloaded" });
    } finally { setBusy(false); }
  }

  return <DropdownMenu>
    <DropdownMenuTrigger asChild><Button variant="outline" size="sm" disabled={busy}><Icon name="download" />{busy ? "Preparing..." : "Download"}<Icon name="chevron" /></Button></DropdownMenuTrigger>
    <DropdownMenuContent align="end">
      <DropdownMenuItem onSelect={() => void exportLead("pdf")}><Icon name="download" />PDF</DropdownMenuItem>
      <DropdownMenuItem onSelect={() => void exportLead("xlsx")}><Icon name="download" />Excel</DropdownMenuItem>
    </DropdownMenuContent>
  </DropdownMenu>;
}