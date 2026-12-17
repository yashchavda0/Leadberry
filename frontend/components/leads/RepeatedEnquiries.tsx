"use client";

import DOMPurify from "isomorphic-dompurify";
import { formatDate } from "@/lib/crm";
import { ErrorNotice, Loading } from "@/components/Ui";
import { Button } from "@/components/ui/button";

type Enquiry = { id: string; product: string; enquiry: string | null; source_provider: string; received_at: string; snapshot_available?: boolean; custom_fields?: { key: string; label: string; value: string | number | boolean | string[] | null }[] };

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
      {!restricted && entry.snapshot_available === false && <p className="muted">Historical form values unavailable.</p>}
      {!restricted && Boolean(entry.custom_fields?.length) && <dl>{entry.custom_fields?.map(field => <div key={field.key}><dt>{field.label}</dt><dd>{Array.isArray(field.value) ? field.value.join(", ") || "-" : field.value === null || field.value === "" ? "-" : typeof field.value === "boolean" ? field.value ? "Yes" : "No" : field.value}</dd></div>)}</dl>}
    </li>)}</ul> : !error && <p className="muted">No enquiry history recorded.</p>}
  </section>;
}