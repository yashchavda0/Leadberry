"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import Icon from "@/components/Icon";
import { crm, type Identity } from "@/lib/crm";
import { enqueueHeartbeat, listPendingHeartbeats, removeHeartbeat, type PendingHeartbeat } from "@/lib/session-heartbeats";

type Timing = {
  session_warning_at: string;
  session_expires_at: string;
  server_time: string;
};

const STORAGE_KEY = "crm-session-timing";

function clockOffset(timing: Timing) {
  return new Date(timing.server_time).getTime() - Date.now();
}

export default function SessionIdleMonitor({ identity, logout }: { identity: Identity; logout: (reason?: "idle" | "manual") => Promise<void> }) {
  const [timing, setTiming] = useState<Timing | null>(() => identity.session_warning_at && identity.session_expires_at && identity.server_time ? identity as Timing : null);
  const [warning, setWarning] = useState(false);
  const [remaining, setRemaining] = useState(0);
  const [ending, setEnding] = useState(false);
  const pendingActivity = useRef(false);
  const heartbeatQueue = useRef<PendingHeartbeat[]>([]);
  const activityVersion = useRef(0);
  const [queueReady, setQueueReady] = useState(false);
  const lastHeartbeat = useRef(0);
  const retryDelay = useRef(1000);
  const nextRetryAt = useRef(0);
  const heartbeatBusy = useRef(false);
  const endingRef = useRef(false);
  const serverOffset = useRef(0);

  const applyTiming = useCallback((next: Timing, broadcast = true) => {
    serverOffset.current = clockOffset(next);
    setTiming(next);
    if (broadcast) {
      try { localStorage.setItem(STORAGE_KEY, JSON.stringify(next)); } catch {}
    }
    const serverNow = Date.now() + serverOffset.current;
    setWarning(serverNow >= new Date(next.session_warning_at).getTime());
  }, []);

  const heartbeat = useCallback(async (force = false) => {
    const sessionId = identity.session_id;
    if (!sessionId || !queueReady || heartbeatBusy.current || endingRef.current || (!force && warning) || (!force && Date.now() < nextRetryAt.current)) return false;
    if (!force && !pendingActivity.current && !heartbeatQueue.current.length) return false;
    heartbeatBusy.current = true;
    const sentActivityVersion = activityVersion.current;
    try {
      let event = heartbeatQueue.current[0];
      if (!event) {
        event = await enqueueHeartbeat(sessionId);
        heartbeatQueue.current.push(event);
      }
      const next = await crm<Timing>("/auth/session/activity", {
        method: "POST",
        body: JSON.stringify({ heartbeat_id: event.id }),
        signal: AbortSignal.timeout(10000),
      });
      await removeHeartbeat(event.id);
      heartbeatQueue.current = heartbeatQueue.current.filter(item => item.id !== event.id);
      pendingActivity.current = activityVersion.current !== sentActivityVersion || heartbeatQueue.current.length > 0;
      lastHeartbeat.current = Date.now();
      retryDelay.current = 1000;
      nextRetryAt.current = 0;
      applyTiming(next);
      return true;
    } catch {
      nextRetryAt.current = Date.now() + retryDelay.current;
      retryDelay.current = Math.min(30000, retryDelay.current * 2);
      return false;
    } finally {
      heartbeatBusy.current = false;
    }
  }, [applyTiming, identity.session_id, queueReady, warning]);

  const endSession = useCallback(async (reason: "idle" | "manual" = "manual") => {
    if (endingRef.current) return;
    if (queueReady && (pendingActivity.current || heartbeatQueue.current.length > 0)) {
      for (let attempt = 0; attempt < 3 && (pendingActivity.current || heartbeatQueue.current.length > 0); attempt += 1) {
        if (!(await heartbeat(true))) break;
      }
    }
    endingRef.current = true;
    setEnding(true);
    try { await logout(reason); } catch { /* The server may already have expired the session. */ }
  }, [heartbeat, logout, queueReady]);

  useEffect(() => {
    let active = true;
    if (!identity.session_id) return () => { active = false; };
    setQueueReady(false);
    void listPendingHeartbeats(identity.session_id).then(events => {
      if (!active) return;
      heartbeatQueue.current = events;
      pendingActivity.current = pendingActivity.current || events.length > 0;
      setQueueReady(true);
    }).catch(() => {
      if (active) setQueueReady(false);
    });
    return () => { active = false; };
  }, [identity.session_id]);

  useEffect(() => {
    if (queueReady && (heartbeatQueue.current.length > 0 || pendingActivity.current)) void heartbeat();
  }, [heartbeat, queueReady]);

  useEffect(() => {
    if (identity.session_warning_at && identity.session_expires_at && identity.server_time) {
      applyTiming(identity as Timing, false);
    }
  }, [identity, applyTiming]);

  useEffect(() => {
    const retryPending = () => {
      nextRetryAt.current = 0;
      if (heartbeatQueue.current.length > 0 || pendingActivity.current) void heartbeat();
    };
    const markActivity = () => {
      if (!warning) {
        activityVersion.current += 1;
        pendingActivity.current = true;
      }
    };
    const sync = (event: StorageEvent) => {
      if (event.key !== STORAGE_KEY || !event.newValue) return;
      try { applyTiming(JSON.parse(event.newValue) as Timing, false); } catch { /* Ignore stale or malformed timing. */ }
    };
    const options = { capture: true, passive: true };
    window.addEventListener("pointerdown", markActivity, options);
    window.addEventListener("keydown", markActivity, true);
    window.addEventListener("touchstart", markActivity, options);
    window.addEventListener("wheel", markActivity, options);
    window.addEventListener("online", retryPending);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener("pointerdown", markActivity, true);
      window.removeEventListener("keydown", markActivity, true);
      window.removeEventListener("touchstart", markActivity, true);
      window.removeEventListener("wheel", markActivity, true);
      window.removeEventListener("online", retryPending);
      window.removeEventListener("storage", sync);
    };
  }, [applyTiming, heartbeat, warning]);

  useEffect(() => {
    if (!timing) return;
    const tick = () => {
      const serverNow = Date.now() + serverOffset.current;
      const expiresAt = new Date(timing.session_expires_at).getTime();
      const warningAt = new Date(timing.session_warning_at).getTime();
      setRemaining(Math.max(0, Math.ceil((expiresAt - serverNow) / 1000)));
      if (serverNow >= expiresAt) { void endSession("idle"); return; }
      if (serverNow >= warningAt) setWarning(true);
      if (!warning && pendingActivity.current && (Date.now() - lastHeartbeat.current >= 15000 || serverNow >= warningAt - 15000)) void heartbeat();
    };
    tick();
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [endSession, heartbeat, timing, warning]);

  async function continueWorking() {
    if (await heartbeat(true)) {
      setWarning(false);
      endingRef.current = false;
    }
  }

  const minutes = Math.floor(remaining / 60);
  const seconds = String(remaining % 60).padStart(2, "0");
  return <Dialog open={warning} onOpenChange={open => { if (!open) void endSession(); }}>
    <DialogContent size="sm" className="session-idle-dialog" hideClose onEscapeKeyDown={() => { void endSession(); }} onPointerDownOutside={event => event.preventDefault()}>
      <DialogHeader className="session-idle-header">
        <span className="session-idle-icon" aria-hidden="true"><Icon name="clock" size={26} /></span>
        <span className="session-idle-eyebrow">Session security</span>
        <DialogTitle>Your session is about to expire</DialogTitle>
        <DialogDescription>You have been inactive. Continue working to stay signed in, or log out of this workspace now.</DialogDescription>
      </DialogHeader>
      <div className="session-idle-countdown" role="timer" aria-live="polite">
        <span className="session-idle-time">{minutes}:{seconds}</span>
        <span className="session-idle-countdown-label">Time remaining</span>
        <span className="session-idle-countdown-note">Continue before the timer reaches zero to stay signed in.</span>
      </div>
      <div className="session-idle-actions">
        <Button type="button" variant="outline" disabled={ending} onClick={() => void endSession()}>Log out</Button>
        <Button type="button" disabled={ending} onClick={() => void continueWorking()}><Icon name="play" />Continue working</Button>
      </div>
    </DialogContent>
  </Dialog>;
}
