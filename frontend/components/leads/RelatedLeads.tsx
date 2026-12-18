"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ArrowUpRight, History, Mail, Phone } from "lucide-react";
import { usePaged } from "@/lib/hooks";
import type { Answer, FormField } from "@/lib/lead-form";
import { useSession } from "@/components/Session";
import ColumnPicker from "@/components/ColumnPicker";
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
  custom_fields: Record<string, Answer>;
};

export default function RelatedLeads({ leadId, fields }: { leadId: string; fields: FormField[] }) {
  const { can, identity } = useSession();
  const [selected, setSelected] = useState<string[]>([]);
  const storageKey = `crm-related-fields:${identity?.organization_id}:${identity?.membership_id}:${leadId}`;
  const available = can("leads.pii.view") ? fields.filter(field => field.source === "custom") : [];
  const visible = available.filter(field => selected.includes(field.key));
  useEffect(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(storageKey) || "[]");
      setSelected(Array.isArray(saved) ? saved.filter((value): value is string => typeof value === "string") : []);
    } catch { setSelected([]); }
  }, [storageKey]);
  function chooseFields(next: string[]) {
    setSelected(next);
    try { localStorage.setItem(storageKey, JSON.stringify(next)); } catch {}
  }
  const list = usePaged<RelatedLead>(`/leads/${encodeURIComponent(leadId)}/related`);
  return <section className="related-leads" aria-labelledby="related-leads-heading">
    <div className="related-leads-toolbar"><h2 id="related-leads-heading">Possible matching leads</h2>{available.length > 0 && <ColumnPicker columns={available.map(field => ({ key: field.key, label: field.label }))} selected={selected} defaults={[]} onChange={chooseFields} flipWhenNeeded />}</div>
    <ErrorNotice error={list.error} onRetry={list.reload} what="matching leads" />
    {list.loading ? <Loading /> : !list.error && (list.data?.data.length ? <ScrollArea className={`related-leads-scroll${list.data.data.length === 1 ? " has-single-lead" : ""}`} direction="x" label="Matching leads"><table className="related-leads-table"><colgroup>
      <col className="related-col-name" /><col className="related-col-company" /><col className="related-col-matched" /><col className="related-col-status" /><col className="related-col-owner" /><col className="related-col-product" /><col className="related-col-source" />{visible.map(field => <col className="related-col-custom" key={field.key} />)}<col className="related-col-actions" />
    </colgroup><thead><tr><th scope="col">Name</th><th scope="col">Company</th><th scope="col">Matched</th><th scope="col">Status</th><th scope="col">Owner</th><th scope="col">Product</th><th scope="col">Source</th>{visible.map(field => <th scope="col" key={field.key}>{field.label}</th>)}<th scope="col">History</th></tr></thead><tbody>{list.data.data.map(lead => <tr key={lead.id} className="related-lead">
      <td data-label="Name"><Link href={`/leads/${encodeURIComponent(lead.id)}`}><strong>{lead.name}</strong></Link></td>
      <td data-label="Company">{lead.company || "-"}</td>
      <td data-label="Matched">{lead.copy_match && <span className="related-lead-match">Linked lead</span>}{lead.email_match && <span className="related-lead-match"><Mail size={14} aria-hidden="true" /><span><span className="sr-only">Email: </span>{lead.email || "-"}</span></span>}{lead.phone_match && <span className="related-lead-match"><Phone size={14} aria-hidden="true" /><span><span className="sr-only">Phone: </span>{lead.phone || "-"}</span></span>}{!lead.copy_match && !lead.email_match && !lead.phone_match && "-"}</td>
      <td data-label="Status"><span className="lead-status"><span className="status-dot" style={{ background: lead.status_color }} />{lead.status}</span></td>
      <td data-label="Owner">{lead.assignee || "Unassigned"}</td>
      <td data-label="Product">{lead.product || "-"}</td>
      <td data-label="Source">{lead.source_account_name || lead.source_provider || "-"}</td>
      {visible.map(field => <td data-label={field.label} key={field.key}>{formatCustomValue(lead.custom_fields?.[field.key])}</td>)}
      <td data-label="History"><div className="related-lead-history-actions"><Tip label="View enquiry"><Button variant="ghost" size="icon" className="related-lead-history" asChild><Link href={`/leads/${encodeURIComponent(lead.id)}?tab=enquiry`} aria-label={`View enquiry for ${lead.name}`}><ArrowUpRight size={16} /></Link></Button></Tip><Tip label="View timeline"><Button variant="ghost" size="icon" className="related-lead-history" asChild><Link href={`/leads/${encodeURIComponent(lead.id)}?tab=activity`} aria-label={`View timeline for ${lead.name}`}><History size={16} /></Link></Button></Tip></div></td>
    </tr>)}</tbody></table></ScrollArea> : <p className="muted">No matching lead records found.</p>)}
    {(list.hasPrevious || list.data?.next_cursor) && <Pagination list={list} />}
  </section>;
}

function formatCustomValue(value: Answer | undefined) {
  if (value === null || value === undefined || value === "") return "-";
  if (Array.isArray(value)) return value.length ? value.join(", ") : "-";
  return typeof value === "boolean" ? value ? "Yes" : "No" : String(value);
}