"use client";

import { Guard, useSession } from "@/components/Session";
import { useState } from "react";
import { Building2, UsersRound } from "lucide-react";
import { ErrorNotice, Loading } from "@/components/Ui";
import { useNotify } from "@/components/Notifications";
import FormBuilder from "@/components/lead-form/FormBuilder";
import { Button } from "@/components/ui/button";
import { crm, errorMessage } from "@/lib/crm";
import { useResource } from "@/lib/hooks";
import type { FormDraft } from "@/lib/lead-form";
import type { Team } from "@/lib/crm";

export default function LeadFieldsPage() {
  return <Guard permission="settings.view"><LeadFields /></Guard>;
}

function LeadFields() {
  const { can } = useSession();
  const notify = useNotify();
  const [teamId, setTeamId] = useState("");
  const [assignmentBusy, setAssignmentBusy] = useState(false);
  const [dirty, setDirty] = useState(false);
  const teams = useResource<{ data: Pick<Team, "id" | "name" | "is_active" | "uses_team_form">[] }>("/teams/form-scopes");
  const draft = useResource<FormDraft>(teamId ? `/lead-form/draft?team_id=${teamId}` : "/lead-form/draft");
  const selectedTeam = teams.data?.data.find(team => team.id === teamId);
  const dedicatedActive = Boolean(selectedTeam?.uses_team_form && draft.data?.published_revision);
  async function setTeamForm(scope: "default" | "team") {
    if (!teamId) return;
    setAssignmentBusy(true);
    try {
      await crm(`/teams/${teamId}/lead-form`, {
        method: "PUT",
        body: JSON.stringify({ form_scope: scope }),
      });
      teams.reload();
      notify.success(scope === "team" ? "Dedicated team form is now active." : "Team now uses the organization default form.");
    } catch (error) {
      notify.error(errorMessage(error), { title: "Team form assignment could not be saved" });
    } finally {
      setAssignmentBusy(false);
    }
  }
  return <>
    <section className="form-scope-panel" aria-label="Form scope">
      <div className="form-scope-intro">
        <span className="form-scope-icon" aria-hidden="true">{teamId ? <UsersRound size={19} /> : <Building2 size={19} />}</span>
        <div><h2>Form scope</h2><p>Choose the form you want to edit.</p></div>
      </div>
      <div className="form-scope-content">
        <label className="form-scope-selector"><span>Editing</span><select className="select" value={teamId} disabled={assignmentBusy || teams.loading} onChange={event => {
          if (dirty && !window.confirm("Discard unsaved changes and switch forms?")) return;
          setDirty(false);
          setTeamId(event.target.value);
        }}><option value="">Organization form (shared)</option>{(teams.data?.data || []).filter(team => team.is_active).map(team => <option key={team.id} value={team.id}>{team.name} — dedicated form</option>)}</select></label>
        <div className="form-scope-status" aria-live="polite">
          <div className="form-scope-status-copy">
            <span className={`form-scope-badge${dedicatedActive ? " is-active" : ""}`}>{!teamId ? "Shared form" : draft.loading || teams.loading ? "Checking status" : draft.error || teams.error || !selectedTeam ? "Status unavailable" : dedicatedActive ? "Dedicated form active" : "Using shared form"}</span>
            <p>{teamId
              ? draft.loading || teams.loading ? "Loading form status…" : draft.error || teams.error || !selectedTeam ? "Form status could not be loaded." : selectedTeam.uses_team_form
                ? dedicatedActive
                  ? `${selectedTeam.name} uses this dedicated form.`
                  : `${selectedTeam.name} uses the organization form until its dedicated form is published.`
                : `${selectedTeam.name} uses the organization form. Publish this form before activating it.`
              : "Teams without a dedicated form use this shared form. Section access is configured below."}</p>
          </div>
          {teamId && selectedTeam && can("settings.manage") && <Button type="button" size="sm" variant="outline" disabled={assignmentBusy || draft.loading || Boolean(draft.error) || (!selectedTeam.uses_team_form && !draft.data?.published_revision)} onClick={() => void setTeamForm(selectedTeam.uses_team_form ? "default" : "team")}>{assignmentBusy ? "Saving..." : selectedTeam.uses_team_form ? "Use organization form" : "Activate dedicated form"}</Button>}
        </div>
      </div>
    </section>
    <ErrorNotice error={draft.error || teams.error} onRetry={() => { teams.reload(); draft.reload(); }} what="lead form" />
    {draft.loading ? <Loading /> : draft.data && <FormBuilder key={`${teamId || "default"}-${draft.data.version}`} initial={draft.data} teamId={teamId || null} onDirtyChange={setDirty} onPublished={draft.reload} />}
  </>;
}
