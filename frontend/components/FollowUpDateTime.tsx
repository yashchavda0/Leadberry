"use client";

import { useId, type MouseEvent } from "react";

function openPicker(event: MouseEvent<HTMLInputElement>) {
  event.currentTarget.showPicker?.();
}

export function localNowDateTime() {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

export default function FollowUpDateTime({ value, onChange, required = false, disabled = false }: {
  value: string; onChange: (value: string) => void; required?: boolean; disabled?: boolean;
}) {
  const [date = "", time = ""] = value.split("T");
  const labelId = useId();
  function update(nextDate: string, nextTime: string) {
    onChange(nextDate ? `${nextDate}T${nextTime || "00:00"}` : "");
  }
  return <div className="follow-up-datetime" role="group" aria-labelledby={labelId}>
    <span id={labelId} className="lead-status-select-label">Next contact date &amp; time {required && <span aria-hidden="true">*</span>}</span>
    <div className="follow-up-datetime-fields">
      <input className="input" type="date" lang="en-US" aria-label="Next contact date" value={date} onClick={openPicker} onChange={event => update(event.target.value, time)} required={required} disabled={disabled} />
      <input className="input" type="time" lang="en-US" aria-label="Next contact time" value={time} onClick={openPicker} onChange={event => update(date, event.target.value)} required={required} disabled={disabled || !date} />
    </div>
  </div>;
}
