"use client";

import DOMPurify from "isomorphic-dompurify";
import { formatDate } from "@/lib/crm";
import { ErrorNotice, Loading } from "@/components/Ui";
import { Button } from "@/components/ui/button";

type Enquiry = { id: string; product: string; enquiry: string | null; source_provider: string; received_at: string };

export default function RepeatedEnquiries({ entries, loading, error, onRetry, onView, restricted }: {
  entries: Enquiry[] | undefined; loading: boolean; error: string; onRetry: () => void; onView: () => void; restricted: boolean;
}) {
  return <section className="related-leads" aria-labelledby="repeated-enquiries-heading">
    <div className="repeated-enquiries-heading"><h2 id="repeated-enquiries-heading">Enquiries on this lead</h2><Button variant="link" size="sm" onClick={onView}>View enquiries</Button></div>
    <ErrorNotice error={error} onRetry={onRetry} what="enquiry history" />
    {loading ? <Loading /> : entries?.length ? <ul className="repeated-enquiries-list">{entries.map(entry => <li key={entry.id}>
      <div className="repeated-enquiry-heading"><strong>{entry.product || "Product not specified"}</strong><span>{formatDate(entry.received_at)}</span></div>
      <span className="repeated-enquiry-source">{entry.source_provider || "Source not specified"}</span>
      {restricted ? <p>Restricted by contact permission.</p> : entry.enquiry ? <div className="lead-enquiry-html repeated-enquiry-message" dangerouslySetInnerHTML={{ __html: DOMPurify.sanitize(entry.enquiry) }} /> : <p>No enquiry details recorded.</p>}
    </li>)}</ul> : !error && <p className="muted">No enquiry history recorded.</p>}
  </section>;
}