"use client";

import { useState } from "react";
import { UserPlus, UserMinus } from "lucide-react";
import { crm, errorMessage } from "@/lib/crm";
import { usePaged, useResource } from "@/lib/hooks";
import { ErrorNotice, Loading, Pagination } from "@/components/Ui";
import { Button } from "@/components/ui/button";
import { useNotify } from "@/components/Notifications";

type Member = { id: string; display_name: string; status: string };

export default function LeadAccess({ leadId }: { leadId: string }) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState("");
  const access = useResource<{ data: Member[] }>(open ? `/leads/${encodeURIComponent(leadId)}/access` : null);
  const users = usePaged<Member>(open ? `/leads/shareable-users?q=${encodeURIComponent(query.trim())}` : null);
  const notify = useNotify();
  const granted = new Set(access.data?.data.map(member => member.id));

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

  return <section className="lead-access">
    <Button variant="outline" size="sm" aria-expanded={open} onClick={() => setOpen(!open)}><UserPlus size={16} />Manage lead access</Button>
    {open && <div className="lead-access-content">
      <ErrorNotice error={access.error || users.error} />
      {access.loading ? <Loading /> : <>
        {Boolean(access.data?.data.length) && <div className="lead-access-list" aria-label="Users with explicit access">{access.data?.data.map(member => <div key={member.id} className="lead-access-row"><span>{member.display_name}{member.status !== "active" && <span className="muted"> ({member.status})</span>}</span><Button variant="ghost" size="icon" title={`Remove access for ${member.display_name}`} aria-label={`Remove access for ${member.display_name}`} disabled={Boolean(busy)} onClick={() => void change(member, false)}><UserMinus size={16} /></Button></div>)}</div>}
        <label className="form-row"><span>Find a user</span><input className="input" value={query} maxLength={200} onChange={event => setQuery(event.target.value)} /></label>
        {users.loading ? <Loading /> : <div className="lead-access-list">{users.data?.data.filter(member => !granted.has(member.id)).map(member => <div key={member.id} className="lead-access-row"><span>{member.display_name}</span><Button variant="ghost" size="icon" title={`Grant access to ${member.display_name}`} aria-label={`Grant access to ${member.display_name}`} disabled={Boolean(busy)} onClick={() => void change(member, true)}><UserPlus size={16} /></Button></div>)}</div>}
        <Pagination list={users} />
      </>}
    </div>}
  </section>;
}