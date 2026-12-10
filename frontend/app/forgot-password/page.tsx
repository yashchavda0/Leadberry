"use client";

import Link from "next/link";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { ErrorNotice, Field } from "@/components/Ui";
import { useNotify } from "@/components/Notifications";
import { Button } from "@/components/ui/button";
import { crm, errorMessage } from "@/lib/crm";
import { useEmailCodeRequest } from "@/lib/hooks";

export default function ForgotPasswordPage() {
  const router = useRouter();
  const notify = useNotify();
  const codeRequest = useEmailCodeRequest();
  const [account, setAccount] = useState<{ organization_slug: string; email: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function sendCode(next: { organization_slug: string; email: string }) {
    setBusy(true); setError("");
    try { await codeRequest.send("/auth/password-reset/request", `${next.organization_slug}:${next.email.toLowerCase()}`, next); setAccount(next); }
    catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }

  async function request(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    await sendCode({ organization_slug: String(values.get("organization_slug")), email: String(values.get("email")) });
  }

  async function confirm(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!account) return;
    const values = new FormData(event.currentTarget);
    const password = String(values.get("new_password"));
    if (password !== values.get("confirm_password")) { setError("The new passwords do not match."); return; }
    setBusy(true); setError("");
    try {
      await crm("/auth/password-reset/confirm", { method: "POST", body: JSON.stringify({ ...account, code: values.get("code"), new_password: password }) });
      notify.success("Your password has been reset. Sign in with your new password.", { title: "Password reset" });
      router.replace("/login");
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }

  return <div className="auth-container verify-page"><form className="card verify-card" onSubmit={account ? confirm : request}>
    <div className="verify-icon" aria-hidden="true">
      <svg viewBox="0 0 24 24" width="32" height="32" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><rect x="5" y="11" width="14" height="10" rx="2" /><path d="M8 11V7a4 4 0 0 1 8 0v4" /></svg>
    </div>
    <div className="verify-steps" aria-label={`Step ${account ? 2 : 1} of 2`}><span className="verify-step-dot is-active" /><span className={account ? "verify-step-dot is-active" : "verify-step-dot"} /></div>
    <span className="eyebrow">{account ? "STEP 2 OF 2" : "STEP 1 OF 2"}</span>
    <h1>Reset password</h1>
    <p className="muted verify-lead">{account ? "If the account exists, a six-digit code is on its way to the email address. Enter it below with your new password." : "Enter your workspace slug and sign-in email and we'll send you a reset code."}</p>
    <ErrorNotice error={error} />
    <div className="verify-form">
      {!account ? <>
        <Field label="Organization slug"><input className="input" name="organization_slug" required pattern="[a-z0-9](?:[a-z0-9]|-){2,62}" autoComplete="organization" /></Field>
        <Field label="Email"><input className="input" name="email" type="email" required autoComplete="username" /></Field>
      </> : <>
        <Field label="Reset code"><input className="input verify-otp" name="code" inputMode="numeric" autoComplete="one-time-code" placeholder="000000" pattern="[0-9]{6}" minLength={6} maxLength={6} required /></Field>
        <Field label="New password"><input className="input" name="new_password" type="password" autoComplete="new-password" minLength={6} maxLength={128} required /></Field>
        <Field label="Confirm new password"><input className="input" name="confirm_password" type="password" autoComplete="new-password" minLength={6} maxLength={128} required /></Field>
      </>}
    </div>
    <div className="verify-actions">
      <Button type="submit" className="verify-btn verify-btn-primary" disabled={busy}>{busy ? "Please wait..." : account ? "Reset password" : "Send code"}</Button>
      {account && <Button type="button" className="verify-btn" variant="outline" onClick={() => void sendCode(account)} disabled={busy || codeRequest.remaining > 0}>{codeRequest.remaining ? `Resend in ${codeRequest.remaining}s` : "Send a new code"}</Button>}
    </div>
    {account && <button type="button" className="verify-signout" disabled={busy} onClick={() => setAccount(null)}>Change workspace or email</button>}
    <p className="small"><Link className="verify-signout" href="/login">Back to sign in</Link></p>
  </form></div>;
}