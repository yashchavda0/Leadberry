"use client";

import { useState } from "react";
import { Search, UserPlus, UserMinus, X } from "lucide-react";
import { crm, errorMessage } from "@/lib/crm";
import { usePaged, useResource } from "@/lib/hooks";
import { ErrorNotice, Loading, Pagination } from "@/components/Ui";
import { Button } from "@/components/ui/button";
import { Popover, PopoverClose, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Tip } from "@/components/ui/tip";
import { useNotify } from "@/components/Notifications";

type Member = { id: string; display_name: string; email: string | null; status: string };

export default function LeadAccess({ leadId }: { leadId: string }) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState("");
  const access = useResource<{ data: Member[] }>(open ? `/leads/${encodeURIComponent(leadId)}/access` : null);
  const users = usePaged<Member>(open ? `/leads/shareable-users?q=${encodeURIComponent(query.trim())}` : null);
  const notify = useNotify();
  const granted = new Set(access.data?.data.map(member => member.id));
  const candidates = users.data?.data.filter(member => !granted.has(member.id)) ?? [];

  async function change(member: Member, grant: boolean) {
    setBusy(member.id);
    try {
      await crm(`/leads/${encodeURIComponent(leadId)}/access/${encodeURIComponent(member.id)}`, { method: grant ? "PUT" : "DELETE" });
      access.reload();
      notify.success(grant ? `Access granted to ${member.display_name}.` : `Access removed for ${member.display_name}.`);
    } catch (error) {
      notify.error(errorMessage(error), { title: "Lead access could not be updated" });
    } finally { setBusy(""); }
  }

  function memberRow(member: Member, hasAccess: boolean) {
    const person = member.email ? `${member.display_name} (${member.email})` : member.display_name;
    const action = hasAccess ? `Remove access for ${person}` : `Grant access to ${person}`;
    return <li key={member.id} className="lead-access-row">
      <span className="lead-access-avatar" aria-hidden="true">{member.display_name.trim().charAt(0).toUpperCase() || "?"}</span>
      <span className="lead-access-person"><strong>{member.display_name}</strong><span className="lead-access-email">{member.email || "Email unavailable"}</span>{member.status !== "active" && <span className="lead-access-status">{member.status}</span>}</span>
      <Tip label={hasAccess ? "Remove access" : "Grant access"} disabled={Boolean(busy)}><Button type="button" variant="ghost" size="icon" className="lead-access-action" aria-label={action} disabled={Boolean(busy)} onClick={() => void change(member, !hasAccess)}>{hasAccess ? <UserMinus size={16} /> : <UserPlus size={16} />}</Button></Tip>
    </li>;
  }

  return <Popover open={open} onOpenChange={setOpen}>
    <PopoverTrigger asChild><Button variant="outline" size="sm"><UserPlus size={16} />Manage lead access</Button></PopoverTrigger>
    <PopoverContent align="end" className="lead-access-content" aria-label="Manage lead access">
      <header className="lead-access-header"><h2>Lead access</h2><Tip label="Close"><PopoverClose asChild><Button type="button" variant="ghost" size="icon" aria-label="Close lead access"><X size={16} /></Button></PopoverClose></Tip></header>
      <ErrorNotice error={access.error || users.error} onRetry={() => { access.reload(); users.reload(); }} what="lead access" />
      {access.loading ? <Loading /> : !access.error && <>
        <section className="lead-access-section" aria-labelledby="lead-access-shared"><div className="lead-access-section-heading"><h3 id="lead-access-shared">Shared with</h3><span>{access.data?.data.length ?? 0}</span></div>
          {access.data?.data.length ? <ul className="lead-access-list">{access.data.data.map(member => memberRow(member, true))}</ul> : <p className="lead-access-empty">No users have been granted access.</p>}
        </section>
        <section className="lead-access-section" aria-labelledby="lead-access-add"><div className="lead-access-section-heading"><h3 id="lead-access-add">Add people</h3></div>
          <label className="lead-access-search"><span className="sr-only">Search users</span><Search size={16} aria-hidden="true" /><input className="input" placeholder="Name or email" value={query} maxLength={200} onChange={event => setQuery(event.target.value)} /></label>
          {users.loading ? <Loading /> : !users.error && (candidates.length ? <ul className="lead-access-list">{candidates.map(member => memberRow(member, false))}</ul> : users.data && <p className="lead-access-empty">{query.trim() ? "No matching users." : "No other users on this page."}</p>)}
          {(users.hasPrevious || users.data?.next_cursor) && <Pagination list={users} />}
        </section>
      </>}
    </PopoverContent>
  </Popover>;
}