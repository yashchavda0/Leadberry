"use client";

import { useState } from "react";
import LeadAssignmentPicker from "@/components/LeadAssignmentPicker";
import ConfirmDialog from "@/components/ConfirmDialog";
import { useNotify } from "@/components/Notifications";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { crm, errorMessage } from "@/lib/crm";

export default function AssignSelectedLeads({ selected, onClose, onAssigned }: { selected: Record<string, number>; onClose: () => void; onAssigned: () => void }) {
  const notify = useNotify();
  const [team, setTeam] = useState("");
  const [teamName, setTeamName] = useState("");
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const leads = Object.entries(selected).map(([id, row_version]) => ({ id, row_version }));

  async function assign() {
    setBusy(true);
    try {
      const result = await crm<{ count: number }>("/leads/bulk-assignment/selected", { method: "POST", body: JSON.stringify({ team_id: team, leads }) });
      notify.success(`${result.count.toLocaleString()} leads assigned to ${teamName}.`);
      onAssigned();
    } catch (error) {
      notify.error(errorMessage(error), { title: "Leads could not be assigned" });
      setConfirm(false);
    } finally { setBusy(false); }
  }

  return <>
    <Dialog open onOpenChange={open => { if (!open && !busy && !confirm) onClose(); }}>
      <DialogContent className="lead-assignment-dialog selected-leads-dialog">
        <DialogHeader><DialogTitle>Assign selected leads</DialogTitle><DialogDescription>Assign {leads.length.toLocaleString()} selected leads to a team. Existing user assignments remain unchanged.</DialogDescription></DialogHeader>
        <LeadAssignmentPicker path="/teams" label="Team" value={team} emptyLabel="Choose team" allowEmpty={false} onChange={(id, name) => { setTeam(id); setTeamName(name); }} />
        <DialogFooter><Button variant="outline" onClick={onClose}>Cancel</Button><Button disabled={!team || busy} onClick={() => setConfirm(true)}>Review assignment</Button></DialogFooter>
      </DialogContent>
    </Dialog>
    {confirm && <ConfirmDialog title="Assign selected leads?" message={`Assign ${leads.length.toLocaleString()} selected leads to ${teamName}? Their current team will be replaced; assigned users will stay the same.`} confirmLabel="Assign leads" tone="primary" busy={busy} onCancel={() => setConfirm(false)} onConfirm={() => void assign()} />}
  </>;
}