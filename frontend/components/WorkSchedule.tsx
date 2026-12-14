"use client";

import { useEffect, useState } from "react";
import Icon from "@/components/Icon";
import { useNotify } from "@/components/Notifications";
import { Field } from "@/components/Ui";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { crm, errorMessage } from "@/lib/crm";

type Weekday = "monday" | "tuesday" | "wednesday" | "thursday" | "friday" | "saturday" | "sunday";
type WorkWindow = { start: string; end: string };
type WorkSchedule = Record<Weekday, WorkWindow>;
type WorkdayPreset = "weekdays" | "everyday" | "custom";

const DAYS: { key: Weekday; label: string }[] = [
  { key: "monday", label: "Monday" },
  { key: "tuesday", label: "Tuesday" },
  { key: "wednesday", label: "Wednesday" },
  { key: "thursday", label: "Thursday" },
  { key: "friday", label: "Friday" },
  { key: "saturday", label: "Saturday" },
  { key: "sunday", label: "Sunday" },
];

function scheduleKey(schedule: Partial<WorkSchedule>) {
  return JSON.stringify(DAYS.map(({ key }) => schedule[key] || null));
}

export default function WorkSchedule({ editable }: { editable: boolean }) {
  const notify = useNotify();
  const [schedule, setSchedule] = useState<Partial<WorkSchedule>>({});
  const [preset, setPreset] = useState<WorkdayPreset>("custom");
  const [sharedWindow, setSharedWindow] = useState<WorkWindow>({ start: "09:00", end: "17:00" });
  const [differentHours, setDifferentHours] = useState(false);
  const [timezone, setTimezone] = useState("UTC");
  const [configured, setConfigured] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [savedSchedule, setSavedSchedule] = useState("");

  useEffect(() => {
    let active = true;
    void crm<{ days: Partial<WorkSchedule>; timezone: string; configured: boolean }>("/organizations/work-schedule")
      .then(result => {
        if (!active) return;
        const normalized: Partial<WorkSchedule> = {};
        for (const [day, window] of Object.entries(result.days)) {
          normalized[day as Weekday] = { start: window.start.slice(0, 5), end: window.end.slice(0, 5) };
        }
        if (!result.configured) {
          for (const { key } of DAYS.slice(0, 5)) normalized[key] = { start: "09:00", end: "17:00" };
        }
        setSchedule(normalized);
        setSavedSchedule(scheduleKey(normalized));
        const windows = DAYS.map(({ key }) => normalized[key]).filter((window): window is WorkWindow => Boolean(window));
        const firstWindow = windows[0] || { start: "09:00", end: "17:00" };
        setSharedWindow(firstWindow);
        setDifferentHours(new Set(windows.map(window => `${window.start}-${window.end}`)).size > 1);
        const selectedDays = DAYS.filter(({ key }) => normalized[key]);
        setPreset(selectedDays.length === 7 ? "everyday" : selectedDays.length === 5 && DAYS.slice(0, 5).every(({ key }) => normalized[key]) ? "weekdays" : "custom");
        setTimezone(result.timezone);
        setConfigured(result.configured);
      })
      .catch(error => { if (active) setLoadError(errorMessage(error)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, []);

  function choosePreset(nextPreset: WorkdayPreset) {
    setPreset(nextPreset);
    if (nextPreset === "custom") return;
    const days = nextPreset === "weekdays" ? DAYS.slice(0, 5) : DAYS;
    setSchedule(Object.fromEntries(days.map(({ key }) => [key, { ...sharedWindow }])) as Partial<WorkSchedule>);
    setDifferentHours(false);
  }

  function toggleDay(day: Weekday, enabled: boolean) {
    setPreset("custom");
    setSchedule(current => {
      const next = { ...current };
      if (enabled) next[day] = { ...sharedWindow };
      else delete next[day];
      return next;
    });
  }

  function setSharedTime(field: keyof WorkWindow, value: string) {
    const nextWindow = { ...sharedWindow, [field]: value };
    setSharedWindow(nextWindow);
    if (!differentHours) {
      setSchedule(current => Object.fromEntries(
        Object.keys(current).map(day => [day, nextWindow]),
      ) as Partial<WorkSchedule>);
    }
  }

  function setDifferentHoursByDay(enabled: boolean) {
    setDifferentHours(enabled);
    if (!enabled) {
      setSchedule(current => Object.fromEntries(
        Object.keys(current).map(day => [day, { ...sharedWindow }]),
      ) as Partial<WorkSchedule>);
    }
  }

  function setDayTime(day: Weekday, field: keyof WorkWindow, value: string) {
    setSchedule(current => ({ ...current, [day]: { ...current[day]!, [field]: value } }));
  }

  async function save() {
    const windows = differentHours ? Object.values(schedule) : [sharedWindow];
    if (Object.keys(schedule).length && windows.some(window => !window?.start || !window.end || window.start >= window.end)) {
      notify.error("End time must be later than start time.");
      return;
    }
    setBusy(true);
    try {
      await crm("/organizations/work-schedule", { method: "PUT", body: JSON.stringify({ days: schedule }) });
      setConfigured(true);
      setSavedSchedule(scheduleKey(schedule));
      notify.success("Working schedule updated.");
    } catch (error) {
      notify.error(errorMessage(error), { title: "Schedule could not be saved" });
    } finally {
      setBusy(false);
    }
  }

  const selectedDays = DAYS.filter(({ key }) => schedule[key]);
  const invalidHours = selectedDays.some(({ key }) => {
    const window = schedule[key]!;
    return !window.start || !window.end || window.start >= window.end;
  });
  const unsaved = !configured || scheduleKey(schedule) !== savedSchedule;
  const disabled = !editable || busy;

  return <Card id="work-schedule" className="work-schedule-card">
    <CardHeader>
      <CardTitle>Set your team's working week</CardTitle>
      <CardDescription>Choose working days and hours to identify after-hours sign-ins.</CardDescription>
      <span className="work-schedule-timezone"><Icon name="clock" />{timezone}</span>
    </CardHeader>
    <CardContent>
      {loading ? <p className="small muted">Loading schedule...</p> : loadError ? <p className="small" role="alert">{loadError}</p> : <>
        {!configured && <p className="work-schedule-unconfigured"><Icon name="info" />Suggested schedule below. Save your working hours to enable after-hours alerts.</p>}
        {!editable && <p className="work-schedule-unconfigured"><Icon name="info" />You can view this schedule. Contact an organization administrator to change it.</p>}
        <div className="work-schedule-layout">
          <div className="work-schedule-editor">
            <section className="work-schedule-step" aria-labelledby="work-days-heading">
              <div className="work-schedule-step-heading"><span aria-hidden="true">1</span><div><h3 id="work-days-heading">Choose working days</h3><p>Select a preset, or pick individual days below.</p></div></div>
              <div className="workday-presets" role="group" aria-label="Working day presets">
                <Button type="button" size="sm" variant={preset === "weekdays" ? "secondary" : "outline"} disabled={disabled} aria-pressed={preset === "weekdays"} onClick={() => choosePreset("weekdays")}><Icon name="calendar" />Mon - Fri</Button>
                <Button type="button" size="sm" variant={preset === "everyday" ? "secondary" : "outline"} disabled={disabled} aria-pressed={preset === "everyday"} onClick={() => choosePreset("everyday")}>Every day</Button>
              </div>
              <div className="workday-picker" role="group" aria-label="Select working days">
                {DAYS.map(({ key, label }) => <label key={key} className="workday-chip">
                  <input type="checkbox" aria-label={label} checked={Boolean(schedule[key])} disabled={disabled} onChange={event => toggleDay(key, event.target.checked)} />
                  <span>{label.slice(0, 3)}</span><span className="workday-chip-state" aria-hidden="true">{schedule[key] ? <Icon name="check" size={14} /> : <span>-</span>}</span>
                </label>)}
              </div>
            </section>
            <section className="work-schedule-step" aria-labelledby="work-hours-heading">
              <div className="work-schedule-step-heading"><span aria-hidden="true">2</span><div><h3 id="work-hours-heading">Set working hours</h3><p>All times follow your organization timezone.</p></div></div>
              {selectedDays.length ? <>
                <div className="work-hours-mode" role="group" aria-label="Working hours mode">
                  <Button type="button" size="sm" variant={!differentHours ? "secondary" : "ghost"} aria-pressed={!differentHours} disabled={disabled} onClick={() => setDifferentHoursByDay(false)}>Same hours every day</Button>
                  <Button type="button" size="sm" variant={differentHours ? "secondary" : "ghost"} aria-pressed={differentHours} disabled={disabled} onClick={() => setDifferentHoursByDay(true)}>Different hours by day</Button>
                </div>
                {!differentHours ? <div className="workday-shared-hours">
                  <Field label="Start time"><input className="input" type="time" required value={sharedWindow.start} disabled={disabled} aria-invalid={invalidHours} aria-describedby={invalidHours ? "work-hours-error" : undefined} onChange={event => setSharedTime("start", event.target.value)} /></Field>
                  <span className="work-hours-to" aria-hidden="true">to</span>
                  <Field label="End time"><input className="input" type="time" required value={sharedWindow.end} disabled={disabled} aria-invalid={invalidHours} aria-describedby={invalidHours ? "work-hours-error" : undefined} onChange={event => setSharedTime("end", event.target.value)} /></Field>
                  <p>Applies to all {selectedDays.length} selected {selectedDays.length === 1 ? "day" : "days"}.</p>
                </div> : <div className="work-schedule-list">
                  {selectedDays.map(({ key, label }) => {
                    const window = schedule[key]!;
                    const invalid = !window.start || !window.end || window.start >= window.end;
                    return <div key={key} className="work-schedule-row"><strong className="work-schedule-day">{label}</strong><Field label={`${label} start`}><input className="input" type="time" required value={window.start} disabled={disabled} aria-invalid={invalid} aria-describedby={invalid ? "work-hours-error" : undefined} onChange={event => setDayTime(key, "start", event.target.value)} /></Field><Field label={`${label} end`}><input className="input" type="time" required value={window.end} disabled={disabled} aria-invalid={invalid} aria-describedby={invalid ? "work-hours-error" : undefined} onChange={event => setDayTime(key, "end", event.target.value)} /></Field></div>;
                  })}
                </div>}
                {invalidHours && <p id="work-hours-error" className="work-hours-error" role="alert"><Icon name="alert" />Enter a start and end time. End time must be later on the same day.</p>}
              </> : <p className="work-schedule-empty"><Icon name="calendar" />No working days selected. All sign-ins will be treated as after-hours once saved.</p>}
            </section>
          </div>
          <aside className="work-schedule-preview" aria-label="Weekly schedule preview">
            <div className="work-preview-heading"><Icon name="calendar" size={20} /><h3>Your week at a glance</h3></div>
            <p className="work-preview-caption">{selectedDays.length} working {selectedDays.length === 1 ? "day" : "days"} <span aria-hidden="true">/</span> {7 - selectedDays.length} days off</p>
            <dl>{DAYS.map(({ key, label }) => <div key={key} data-working={Boolean(schedule[key])}><dt><span className="work-preview-dot" />{label}</dt><dd>{schedule[key] ? `${schedule[key]!.start || "--:--"} - ${schedule[key]!.end || "--:--"}` : "Day off"}</dd></div>)}</dl>
            <div className="work-schedule-alert-info"><Icon name="info" size={18} /><p>After-hours sign-ins are emailed to active organization owners and user managers. This schedule does not block sign-ins.</p></div>
          </aside>
        </div>
        <div className="work-schedule-savebar"><span role="status">{editable ? unsaved ? "You have unsaved changes" : "All changes saved" : "View-only schedule"}</span>{editable && <Button type="button" disabled={busy || invalidHours || !unsaved} onClick={() => void save()}><Icon name="check" />{busy ? "Saving..." : "Save working hours"}</Button>}</div>
      </>}
    </CardContent>
  </Card>;
}
