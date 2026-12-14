"use client";

import { Guard, useSession } from "@/components/Session";
import WorkSchedule from "@/components/WorkSchedule";

export default function WorkSchedulePage() {
  return <Guard permission="settings.view"><WorkScheduleSettings /></Guard>;
}

function WorkScheduleSettings() {
  const { can } = useSession();
  return <>
    <div className="page-header">
      <div>
        <span className="eyebrow">WORKSPACE SETUP</span>
        <h1>Working hours</h1>
        <p className="muted">Manage your team's weekly schedule and after-hours sign-in alerts.</p>
      </div>
    </div>
    <WorkSchedule editable={can("settings.manage")} />
  </>;
}
