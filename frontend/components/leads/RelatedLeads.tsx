"use client";

import Link from "next/link";
import { ArrowUpRight, History, Mail, Phone } from "lucide-react";
import { usePaged } from "@/lib/hooks";
import { ErrorNotice, Loading, Pagination } from "@/components/Ui";
import { Button } from "@/components/ui/button";
import ScrollArea from "@/components/ScrollArea";
import { Tip } from "@/components/ui/tip";

type RelatedLead = {
  id: string;
  name: string;
  company: string;
  phone: string | null;
  email: string | null;
  product: string;
  source_provider: string;
  source_account_name: string | null;
  status: string;
  status_color: string;
  assignee: string | null;
  phone_match: boolean | null;
  email_match: boolean | null;
  copy_match: boolean;
};

export default function RelatedLeads({ leadId }: { leadId: string }) {
  const list = usePaged<RelatedLead>(`/leads/${encodeURIComponent(leadId)}/related`);
  return <section className="related-leads" aria-labelledby="related-leads-heading">
    <h2 id="related-leads-heading">Possible matching leads</h2>
    <ErrorNotice error={list.error} onRetry={list.reload} what="matching leads" />
    {list.loading ? <Loading /> : !list.error && (list.data?.data.length ? <ScrollArea className="related-leads-scroll" direction="x" label="Matching leads"><table className="related-leads-table"><thead><tr><th scope="col">Name</th><th scope="col">Company</th><th scope="col">Matched</th><th scope="col">Status</th><th scope="col">Owner</th><th scope="col">Product</th><th scope="col">Source</th><th scope="col">History</th></tr></thead><tbody>{list.data.data.map(lead => <tr key={lead.id} className="related-lead">
      <td data-label="Name"><Link href={`/leads/${encodeURIComponent(lead.id)}`}><strong>{lead.name}</strong></Link></td>
      <td data-label="Company">{lead.company || "-"}</td>
      <td data-label="Matched">{lead.copy_match && <span className="related-lead-match">Copied lead</span>}{lead.email_match && <span className="related-lead-match"><Mail size={14} aria-hidden="true" /><span><span className="sr-only">Email: </span>{lead.email || "-"}</span></span>}{lead.phone_match && <span className="related-lead-match"><Phone size={14} aria-hidden="true" /><span><span className="sr-only">Phone: </span>{lead.phone || "-"}</span></span>}{!lead.copy_match && !lead.email_match && !lead.phone_match && "-"}</td>
      <td data-label="Status"><span className="lead-status"><span className="status-dot" style={{ background: lead.status_color }} />{lead.status}</span></td>
      <td data-label="Owner">{lead.assignee || "Unassigned"}</td>
      <td data-label="Product">{lead.product || "-"}</td>
      <td data-label="Source">{lead.source_account_name || lead.source_provider || "-"}</td>
      <td data-label="History"><div className="related-lead-history-actions"><Tip label="View enquiry"><Button variant="ghost" size="icon" className="related-lead-history" asChild><Link href={`/leads/${encodeURIComponent(lead.id)}?tab=enquiry`} aria-label={`View enquiry for ${lead.name}`}><ArrowUpRight size={16} /></Link></Button></Tip><Tip label="View timeline"><Button variant="ghost" size="icon" className="related-lead-history" asChild><Link href={`/leads/${encodeURIComponent(lead.id)}?tab=activity`} aria-label={`View timeline for ${lead.name}`}><History size={16} /></Link></Button></Tip></div></td>
    </tr>)}</tbody></table></ScrollArea> : <p className="muted">No matching lead records found.</p>)}
    {(list.hasPrevious || list.data?.next_cursor) && <Pagination list={list} />}
  </section>;
}