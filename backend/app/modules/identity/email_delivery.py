import asyncio
import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import parseaddr

import httpx

from ...core.settings import Settings

logger = logging.getLogger(__name__)


class EmailDeliveryError(Exception):
    pass


def _copy(purpose: str) -> tuple[str, str, str]:
    if purpose == "verify":
        return (
            "LeadBerry verification code",
            "Verify your email",
            "Use this code to verify your email address and finish setting up your LeadBerry account.",
        )
    return (
        "LeadBerry password reset code",
        "Reset your password",
        "Use this code to reset your LeadBerry password. If you did not request a reset, you can ignore this email.",
    )


def _html(code: str, heading: str, lead: str) -> str:
    return f"""<!DOCTYPE html>
<html>
<body style="margin:0;padding:0;background:#f1f5f9;font-family:'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#0f172a;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f1f5f9;padding:32px 12px;">
    <tr><td align="center">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:480px;background:#ffffff;border-radius:12px;overflow:hidden;">
        <tr><td style="background:#0f766e;padding:24px 32px;color:#ffffff;">
          <div style="font-size:20px;font-weight:700;letter-spacing:0.5px;">LeadBerry</div>
          <div style="font-size:13px;opacity:0.85;margin-top:4px;">Lead intelligence for your team</div>
        </td></tr>
        <tr><td style="padding:32px;">
          <h1 style="margin:0 0 12px;font-size:22px;font-weight:700;color:#0f172a;">{heading}</h1>
          <p style="margin:0 0 8px;font-size:15px;line-height:1.6;">Hello,</p>
          <p style="margin:0 0 24px;font-size:15px;line-height:1.6;color:#334155;">{lead}</p>
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
            <tr><td align="center" style="background:#f0fdfa;border:1px dashed #0f766e;border-radius:10px;padding:20px;">
              <div style="font-size:12px;letter-spacing:2px;text-transform:uppercase;color:#0f766e;font-weight:600;">Your code</div>
              <div style="font-family:'Courier New',Consolas,monospace;font-size:34px;font-weight:700;letter-spacing:10px;color:#0f172a;margin-top:8px;">{code}</div>
            </td></tr>
          </table>
          <p style="margin:24px 0 0;font-size:14px;line-height:1.6;color:#475569;">This code expires <strong>10 minutes after it was first requested</strong>. For your security, never share it with anyone, including LeadBerry staff.</p>
          <p style="margin:28px 0 0;font-size:15px;line-height:1.6;">Regards,<br><strong>The LeadBerry Team</strong></p>
        </td></tr>
        <tr><td style="background:#f8fafc;padding:16px 32px;font-size:12px;line-height:1.5;color:#64748b;text-align:center;">
          This is an automated message. Please do not reply to this email.
        </td></tr>
      </table>
    </td></tr>
  </table>
</body>
</html>"""


async def send_code(
    settings: Settings, recipient: str, code: str, purpose: str
) -> None:
    subject, heading, lead = _copy(purpose)
    text = (
        f"Hello,\n\n{lead}\n\nYour code: {code}\n\n"
        "This code expires 10 minutes after it was first requested. Never share it with anyone.\n\n"
        "Regards,\nThe LeadBerry Team"
    )
    await _send_message(settings, recipient, subject, text, _html(code, heading, lead))


async def send_notification(
    settings: Settings,
    recipient: str,
    subject: str,
    text: str,
    html: str,
) -> None:
    await _send_message(settings, recipient, subject, text, html)


async def _send_message(
    settings: Settings,
    recipient: str,
    subject: str,
    text: str,
    html: str,
) -> None:
    if not settings.smtp_from:
        raise EmailDeliveryError("SMTP_FROM is not configured")
    brevo_api_key = getattr(settings, "brevo_api_key", None)
    resend_api_key = getattr(settings, "resend_api_key", None)

    if brevo_api_key:
        sender_name, sender_email = parseaddr(settings.smtp_from)
        if not sender_email:
            raise EmailDeliveryError("SMTP_FROM must contain a valid email address")
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.post(
                    "https://api.brevo.com/v3/smtp/email",
                    headers={
                        "api-key": brevo_api_key.get_secret_value(),
                        "accept": "application/json",
                        "content-type": "application/json",
                    },
                    json={
                        "sender": {
                            "email": sender_email,
                            **({"name": sender_name} if sender_name else {}),
                        },
                        "to": [{"email": recipient}],
                        "subject": subject,
                        "textContent": text,
                        "htmlContent": html,
                    },
                )
            response.raise_for_status()
            logger.info(
                "brevo_delivery_accepted message_id=%s",
                response.json().get("messageId"),
            )
            return
        except httpx.HTTPStatusError as error:
            logger.warning(
                "brevo_delivery_failed status=%s response=%s",
                error.response.status_code,
                error.response.text[:500],
            )
            raise EmailDeliveryError("Email delivery failed") from error
        except httpx.HTTPError as error:
            logger.warning("brevo_delivery_failed error_type=%s", type(error).__name__)
            raise EmailDeliveryError("Email delivery failed") from error

    if resend_api_key:
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.post(
                    "https://api.resend.com/emails",
                    headers={
                        "Authorization": f"Bearer {resend_api_key.get_secret_value()}"
                    },
                    json={
                        "from": settings.smtp_from,
                        "to": [recipient],
                        "subject": subject,
                        "text": text,
                        "html": html,
                    },
                )
            response.raise_for_status()
            return
        except httpx.HTTPStatusError as error:
            logger.warning(
                "resend_delivery_failed status=%s response=%s",
                error.response.status_code,
                error.response.text[:500],
            )
            raise EmailDeliveryError("Email delivery failed") from error
        except httpx.HTTPError as error:
            logger.warning("resend_delivery_failed error_type=%s", type(error).__name__)
            raise EmailDeliveryError("Email delivery failed") from error

    if not settings.smtp_host:
        raise EmailDeliveryError(
            "SMTP_HOST, RESEND_API_KEY, or BREVO_API_KEY is not configured"
        )
    message = EmailMessage()
    message["From"] = settings.smtp_from
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(text)
    message.add_alternative(html, subtype="html")

    def deliver() -> None:
        context = ssl.create_default_context()
        implicit_tls = settings.smtp_port == 465
        smtp_connection = (
            smtplib.SMTP_SSL(
                settings.smtp_host, settings.smtp_port, timeout=10, context=context
            )
            if implicit_tls
            else smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10)
        )
        with smtp_connection as smtp:
            if not implicit_tls:
                smtp.starttls(context=context)
            if settings.smtp_username:
                smtp.login(
                    settings.smtp_username,
                    (
                        settings.smtp_password.get_secret_value()
                        if settings.smtp_password
                        else ""
                    ),
                )
            smtp.send_message(message)

    try:
        await asyncio.to_thread(deliver)
    except (OSError, smtplib.SMTPException) as error:
        logger.warning(
            "smtp_delivery_failed error_type=%s smtp_status=%s",
            type(error).__name__,
            getattr(error, "smtp_code", None),
        )
        raise EmailDeliveryError("Email delivery failed") from error
