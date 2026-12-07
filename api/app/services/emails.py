"""Email rendering and delivery backends (log, SMTP, Amazon SES)."""

import asyncio
import logging
import smtplib
from email.message import EmailMessage
from email.utils import parseaddr
from html import escape
from typing import Any, Protocol

from app.config import Settings

log = logging.getLogger(__name__)


# --- rendering -------------------------------------------------------------------------------


def render(
    *,
    heading: str,
    body: str,
    url: str,
    button: str = "Open the ticket",
    footer: str = "You get this because of your DevOps Portal notification settings.",
) -> tuple[str, str]:
    """(text, html). Everything that came from people is escaped."""
    text = f"{heading}\n\n{body}\n\n{button}: {url}\n\n--\n{footer}\n".replace("\n\n\n", "\n\n")
    paragraphs = "".join(
        f'<p style="margin:0 0 12px;white-space:pre-wrap">{escape(p)}</p>'
        for p in body.split("\n\n")
        if p.strip()
    )
    html = f"""<!doctype html>
<html><body style="margin:0;background:#f8fafc;font-family:Segoe UI,Helvetica,Arial,sans-serif">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="padding:24px 0">
<tr><td align="center">
<table role="presentation" width="560" cellpadding="0" cellspacing="0"
       style="background:#ffffff;border:1px solid #e2e8f0;border-radius:12px">
<tr><td style="padding:20px 28px;border-bottom:1px solid #f1f5f9;color:#0f766e;font-weight:600">
DevOps Portal</td></tr>
<tr><td style="padding:24px 28px;color:#0f172a;font-size:14px;line-height:1.55">
<h1 style="margin:0 0 16px;font-size:18px;line-height:1.35">{escape(heading)}</h1>
{paragraphs}
<p style="margin:20px 0 0"><a href="{escape(url, quote=True)}"
   style="display:inline-block;background:#0f766e;color:#ffffff;text-decoration:none;
          padding:10px 16px;border-radius:8px;font-weight:600">{escape(button)}</a></p>
</td></tr>
<tr><td style="padding:16px 28px;border-top:1px solid #f1f5f9;color:#64748b;font-size:12px">
{escape(footer)}</td></tr>
</table></td></tr></table></body></html>"""
    return text, html


# --- delivery --------------------------------------------------------------------------------


class Mailer(Protocol):
    async def send(self, to: str, subject: str, text: str, html: str) -> None: ...


class LogMailer:
    """Writes emails to the log instead of sending them (the default)."""

    async def send(self, to: str, subject: str, text: str, html: str) -> None:
        log.info("email (not sent, PORTAL_EMAIL_BACKEND=log) to=%s subject=%s", to, subject)


class SmtpMailer:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _send(self, message: EmailMessage) -> None:
        s = self.settings
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20) as smtp:
            if s.smtp_starttls:
                smtp.starttls()
            if s.smtp_username:
                smtp.login(s.smtp_username, s.smtp_password.get_secret_value())
            smtp.send_message(message)

    async def send(self, to: str, subject: str, text: str, html: str) -> None:
        message = EmailMessage()
        message["From"] = self.settings.email_from
        message["To"] = to
        message["Subject"] = subject
        message.set_content(text)
        message.add_alternative(html, subtype="html")
        await asyncio.to_thread(self._send, message)


class SesMailer:
    """Amazon SES v2. Credentials come from the usual AWS chain (IRSA, instance role, env)."""

    def __init__(self, settings: Settings, client: Any = None) -> None:
        if client is None:
            import boto3

            client = boto3.client("sesv2", region_name=settings.aws_region)
        self.client = client
        self.sender = settings.email_from

    async def send(self, to: str, subject: str, text: str, html: str) -> None:
        await asyncio.to_thread(
            self.client.send_email,
            FromEmailAddress=self.sender,
            Destination={"ToAddresses": [to]},
            Content={
                "Simple": {
                    "Subject": {"Data": subject, "Charset": "UTF-8"},
                    "Body": {
                        "Text": {"Data": text, "Charset": "UTF-8"},
                        "Html": {"Data": html, "Charset": "UTF-8"},
                    },
                }
            },
        )


def make_mailer(settings: Settings) -> Mailer:
    match settings.email_backend:
        case "smtp":
            return SmtpMailer(settings)
        case "ses":
            return SesMailer(settings)
    return LogMailer()


def valid_address(address: str | None) -> bool:
    return bool(address) and "@" in parseaddr(address or "")[1]
