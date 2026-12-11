"use client";

import { useState } from "react";
import LeadAssignmentPicker from "@/components/LeadAssignmentPicker";
import ConfirmDialog from "@/components/ConfirmDialog";
import { useNotify } from "@/components/Notifications";
import { ErrorNotice, Loading } from "@/components/Ui";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { crm, errorMessage } from "@/lib/crm";
import { useResource } from "@/lib/hooks";

type Mode = "team" | "user" | "round_robin";

export default function BulkAssignLeads({ onClose, onAssigned }: { onClose: () => void; onAssigned: () => void }) {
  const notify = useNotify();
  const count = useResource<{ count: number }>("/leads/bulk-assignment/unassigned");
  const [mode, setMode] = useState<Mode>("team");
  const [team, setTeam] = useState("");
  const [member, setMember] = useState("");
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const valid = count.data && count.data.count > 0 && (mode === "user" ? Boolean(member) : Boolean(team));

  async function assign() {
    if (!count.data) return;
    setBusy(true);
    try {
      const result = await crm<{ count: number }>("/leads/bulk-assignment/unassigned", {
        method: "POST",
        body: JSON.stringify({ mode, team_id: team || null, assigned_membership_id: mode === "user" ? member : null, expected_count: count.data.count }),
      });
      notify.success(`${result.count.toLocaleString()} leads updated.`);
      onAssigned();
    } catch (error) {
      notify.error(errorMessage(error), { title: "Leads could not be assigned" });
      setConfirm(false);
      count.reload();
    } finally { setBusy(false); }
  }

  return <>
    <Dialog open onOpenChange={open => { if (!open && !busy && !confirm) onClose(); }}>
      <DialogContent className="lead-assignment-dialog">
        <DialogHeader>
          <DialogTitle>Assign unassigned leads</DialogTitle>
          <DialogDescription>Applies to all active leads without an assigned user, regardless of current filters.</DialogDescription>
        </DialogHeader>
        <div className="form-grid single">
          <ErrorNotice error={count.error} />
          {count.loading ? <Loading /> : count.data && <p>{count.data.count.toLocaleString()} unassigned leads</p>}
          <label className="form-row"><span>Assignment</span><select className="select" value={mode} onChange={event => setMode(event.target.value as Mode)}>
            <option value="team">Team only</option><option value="user">One user</option><option value="round_robin">Distribute across team</option>
          </select></label>
          {mode === "user" && <LeadAssignmentPicker path="/leads/assignees" label="User" value={member} emptyLabel="Choose user" onChange={setMember} />}
          <LeadAssignmentPicker path="/teams" label={mode === "user" ? "Team (optional)" : "Team"} value={team} emptyLabel={mode === "user" ? "No team" : "Choose team"} onChange={setTeam} />
          <p className="small muted">This replaces any existing team on these leads. Already assigned and archived leads are not changed.</p>
        </div>
        <DialogFooter><Button variant="outline" onClick={onClose}>Cancel</Button><Button disabled={!valid || busy || count.loading} onClick={() => setConfirm(true)}>Review assignment</Button></DialogFooter>
      </DialogContent>
    </Dialog>
    {confirm && <ConfirmDialog title="Assign all unassigned leads?" message={`This updates ${count.data?.count.toLocaleString()} active leads across all sources and teams, including leads outside the current filters. Existing team assignments on those leads will be replaced.`} confirmLabel="Assign leads" tone="primary" busy={busy} onCancel={() => setConfirm(false)} onConfirm={() => void assign()} />}
  </>;
}