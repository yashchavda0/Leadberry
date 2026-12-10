"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { crm, type Identity } from "@/lib/crm";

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
  const lastHeartbeat = useRef(0);
  const heartbeatBusy = useRef(false);
  const endingRef = useRef(false);
  const serverOffset = useRef(0);

  const endSession = useCallback(async (reason: "idle" | "manual" = "manual") => {
    if (endingRef.current) return;
    endingRef.current = true;
    setEnding(true);
    try { await logout(reason); } catch { /* The server may already have expired the session. */ }
  }, [logout]);

  const applyTiming = useCallback((next: Timing, broadcast = true) => {
    serverOffset.current = clockOffset(next);
    setTiming(next);
    if (broadcast) localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    const serverNow = Date.now() + serverOffset.current;
    setWarning(serverNow >= new Date(next.session_warning_at).getTime());
  }, []);

  const heartbeat = useCallback(async (force = false) => {
    if (heartbeatBusy.current || endingRef.current || (!force && warning)) return false;
    heartbeatBusy.current = true;
    try {
      const next = await crm<Timing>("/auth/session/activity", { method: "POST" });
      pendingActivity.current = false;
      lastHeartbeat.current = Date.now();
      applyTiming(next);
      return true;
    } catch {
      return false;
    } finally {
      heartbeatBusy.current = false;
    }
  }, [applyTiming, warning]);

  useEffect(() => {
    if (identity.session_warning_at && identity.session_expires_at && identity.server_time) {
      applyTiming(identity as Timing, false);
    }
  }, [identity, applyTiming]);

  useEffect(() => {
    const markActivity = () => { if (!warning) pendingActivity.current = true; };
    const sync = (event: StorageEvent) => {
      if (event.key !== STORAGE_KEY || !event.newValue) return;
      try { applyTiming(JSON.parse(event.newValue) as Timing, false); } catch { /* Ignore stale or malformed timing. */ }
    };
    const options = { capture: true, passive: true };
    window.addEventListener("pointerdown", markActivity, options);
    window.addEventListener("keydown", markActivity, true);
    window.addEventListener("touchstart", markActivity, options);
    window.addEventListener("wheel", markActivity, options);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener("pointerdown", markActivity, true);
      window.removeEventListener("keydown", markActivity, true);
      window.removeEventListener("touchstart", markActivity, true);
      window.removeEventListener("wheel", markActivity, true);
      window.removeEventListener("storage", sync);
    };
  }, [applyTiming, warning]);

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
    <DialogContent size="sm" className="session-idle-dialog" onEscapeKeyDown={() => { void endSession(); }} onPointerDownOutside={event => event.preventDefault()}>
      <DialogHeader>
        <DialogTitle>You have been idle</DialogTitle>
        <DialogDescription>Your session will end to protect this workspace. Continue working to keep this session active.</DialogDescription>
      </DialogHeader>
      <div className="session-idle-countdown" role="timer" aria-live="polite"><span>{minutes}:{seconds}</span><small>until automatic logout</small></div>
      <div className="ui-dialog-footer"><Button type="button" variant="outline" disabled={ending} onClick={() => void endSession()}>Log out now</Button><Button type="button" disabled={ending} onClick={() => void continueWorking()}>Continue working</Button></div>
    </DialogContent>
  </Dialog>;
}
