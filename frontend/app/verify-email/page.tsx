"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import OrganizationProfileStep from "@/components/OrganizationProfileStep";
import { useSession } from "@/components/Session";
import { ErrorNotice } from "@/components/Ui";
import { Button } from "@/components/ui/button";
import { crm, errorMessage, homeFor } from "@/lib/crm";
import { rememberedPage } from "@/lib/resume-page";
import { useEmailCodeRequest } from "@/lib/hooks";

export default function VerifyEmailPage() {
  const { identity, reload, logout } = useSession();
  const router = useRouter();
  const codeRequest = useEmailCodeRequest();
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);
  const [error, setError] = useState("");
  const [profile, setProfile] = useState<{ name: string; timezone: string; home: string } | null>(null);

  async function send() {
    setBusy(true); setError("");
    try { await codeRequest.send("/auth/email-verification/request", identity?.user_id || "verify"); setSent(true); }
    catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }

  async function confirm(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError("");
    const code = String(new FormData(event.currentTarget).get("code") || "");
    try {
      await crm<void>("/auth/email-verification/confirm", { method: "POST", body: JSON.stringify({ code }) });
      const current = await reload();
      if (!current) { setError("Your workspace could not be loaded. Please sign in again."); return; }
      const setup = sessionStorage.getItem("crm-organization-setup");
      sessionStorage.removeItem("crm-organization-setup");
      const next = sessionStorage.getItem("crm-verification-next");
      sessionStorage.removeItem("crm-verification-next");
      if (current.password_change_required) router.replace("/password-change");
      else if (setup) setProfile(JSON.parse(setup));
      else router.replace(next === "/account/setup" ? next : rememberedPage(current) || homeFor(current));
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }

  if (profile) return <div className="auth-container"><OrganizationProfileStep {...profile} onDone={() => router.replace(profile.home)} /></div>;
  if (!identity) return null;
  return <div className="auth-container verify-page"><form className="card verify-card" onSubmit={confirm}>
    <div className="verify-icon" aria-hidden="true">
      <svg viewBox="0 0 24 24" width="32" height="32" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><rect x="3" y="5" width="18" height="14" rx="2" /><path d="m3 7 9 6 9-6" /></svg>
    </div>
    <span className="eyebrow">ONE LAST STEP</span>
    <h1>Verify your email</h1>
    <p className="muted verify-lead">{sent ? "We sent a six-digit code to your account email. Enter it below while it's fresh." : "We'll send a six-digit code to your account email to confirm it's really you."}</p>
    <ErrorNotice error={error} />
    {sent && <div className="verify-code">
      <label htmlFor="verify-code-input">Enter your code</label>
      <input id="verify-code-input" className="input" name="code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" minLength={6} maxLength={6} placeholder="000000" required autoFocus />
    </div>}
    <div className="verify-actions">
      {sent && <Button type="submit" className="verify-btn verify-btn-primary" disabled={busy}>{busy ? "Checking..." : "Verify email"}</Button>}
      <Button type="button" className={sent ? "verify-btn" : "verify-btn verify-btn-primary"} variant={sent ? "outline" : "default"} disabled={busy || codeRequest.remaining > 0} onClick={() => void send()}>{busy ? "Please wait..." : codeRequest.remaining ? `Resend in ${codeRequest.remaining}s` : sent ? "Send a new code" : "Send code"}</Button>
    </div>
    <button type="button" className="verify-signout" disabled={busy} onClick={() => void logout()}>Not you? Sign out</button>
  </form></div>;
}