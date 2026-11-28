"""SMTP email delivery with mandatory safety confirmation for ISP complaints."""

from __future__ import annotations

from datetime import datetime, timezone
from email.message import EmailMessage
import mimetypes
import os
from pathlib import Path
import smtplib
import ssl

from netupgrader.config import Config, EmailConfig
from netupgrader.reporter import ComplaintDraft
from netupgrader.storage import clear_pending_complaint, record_sent_complaint


SMTP_PRESETS: dict[str, dict] = {
    "gmail": {
        "label": "Gmail",
        "smtp_host": "smtp.gmail.com",
        "smtp_port": 587,
        "use_tls": True,
        "use_ssl": False,
        "help_note": (
            "Enable 2-Step Verification on your Google account, then create an App Password "
            "at Google Account -> Security -> App passwords."
        ),
    },
    "outlook": {
        "label": "Outlook / Microsoft 365",
        "smtp_host": "smtp-mail.outlook.com",
        "smtp_port": 587,
        "use_tls": True,
        "use_ssl": False,
        "help_note": (
            "Use an App Password if two-step verification is enabled on your Microsoft account "
            "(Security -> Advanced security options -> App passwords)."
        ),
    },
    "yahoo": {
        "label": "Yahoo Mail",
        "smtp_host": "smtp.mail.yahoo.com",
        "smtp_port": 587,
        "use_tls": True,
        "use_ssl": False,
        "help_note": (
            "Generate a third-party App Password under Yahoo Account Security -> "
            "Generate and manage app passwords."
        ),
    },
    "icloud": {
        "label": "iCloud Mail",
        "smtp_host": "smtp.mail.me.com",
        "smtp_port": 587,
        "use_tls": True,
        "use_ssl": False,
        "help_note": (
            "Create an App-Specific Password at appleid.apple.com -> Sign-In and Security -> "
            "App-Specific Passwords."
        ),
    },
    "fastmail": {
        "label": "Fastmail",
        "smtp_host": "smtp.fastmail.com",
        "smtp_port": 587,
        "use_tls": True,
        "use_ssl": False,
        "help_note": (
            "Create an SMTP App Password in Fastmail under Settings -> Privacy & Security -> "
            "Integrations -> App Passwords."
        ),
    },
}


class MailerError(RuntimeError):
    """Raised when email configuration is incomplete or SMTP delivery fails."""


def _resolve_password(email_cfg: EmailConfig, password_override: str | None) -> str:
    """Resolve SMTP password from override, config, or environment variable."""
    if password_override:
        return password_override
    if email_cfg.password:
        return email_cfg.password
    return os.environ.get("NETUPGRADER_EMAIL_PASSWORD", "")


def send_email(
    email_cfg: EmailConfig,
    to_address: str,
    subject: str,
    body_text: str,
    body_html: str | None = None,
    attachment_path: Path | None = None,
    password_override: str | None = None,
) -> None:
    """Send an email via stdlib smtplib supporting STARTTLS (587) and SSL (465)."""
    recipient = (to_address or "").strip()
    if not recipient:
        raise MailerError("Recipient email address is required.")

    smtp_host = (email_cfg.smtp_host or "").strip()
    if not smtp_host:
        raise MailerError("SMTP host is not configured.")

    use_ssl = bool(email_cfg.use_ssl)
    use_tls = bool(email_cfg.use_tls) and not use_ssl
    smtp_port = int(email_cfg.smtp_port or (465 if use_ssl else 587))

    from_address = (email_cfg.from_address or email_cfg.username or "").strip()
    if not from_address:
        raise MailerError("Sender address (from_address or username) is not configured.")

    username = (email_cfg.username or "").strip()
    password = _resolve_password(email_cfg, password_override)
    if username and not password:
        raise MailerError(
            "Email password is missing. Configure an app password or set NETUPGRADER_EMAIL_PASSWORD."
        )

    msg = EmailMessage()
    msg["From"] = from_address
    msg["To"] = recipient
    msg["Subject"] = subject
    msg.set_content(body_text)

    if body_html:
        msg.add_alternative(body_html, subtype="html")

    if attachment_path is not None:
        att_path = Path(attachment_path)
        if not att_path.is_file():
            raise MailerError(f"Attachment file does not exist: {att_path}")
        guessed_type, _ = mimetypes.guess_type(att_path.name)
        if guessed_type and "/" in guessed_type:
            maintype, subtype = guessed_type.split("/", 1)
        elif att_path.suffix.lower() == ".csv":
            maintype, subtype = "text", "csv"
        else:
            maintype, subtype = "application", "octet-stream"
        msg.add_attachment(
            att_path.read_bytes(),
            maintype=maintype,
            subtype=subtype,
            filename=att_path.name,
        )

    context = ssl.create_default_context()
    try:
        if use_ssl:
            with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=30, context=context) as server:
                if username:
                    server.login(username, password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as server:
                server.ehlo()
                if use_tls:
                    server.starttls(context=context)
                    server.ehlo()
                if username:
                    server.login(username, password)
                server.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        raise MailerError(
            f"Failed to send email via {smtp_host}:{smtp_port}: {exc}"
        ) from exc


def send_complaint(
    draft: ComplaintDraft,
    config: Config,
    confirmed: bool = False,
    password_override: str | None = None,
    data_dir: Path | None = None,
) -> dict:
    """Send an ISP complaint email with strict confirmation enforcement.

    CRITICAL SAFETY GUARD: When ``config.confirm_before_send`` is True and ``confirmed``
    is False, raises ``PermissionError`` without sending any email or modifying storage.
    """
    if config.confirm_before_send and not confirmed:
        raise PermissionError("Final confirmation required before sending complaint.")

    to_email = (draft.to_email or config.provider_email or "").strip()
    if not to_email:
        raise MailerError("Provider support email address is required before sending a complaint.")

    attachment = Path(draft.attachment_path) if draft.attachment_path else None
    send_email(
        email_cfg=config.email,
        to_address=to_email,
        subject=draft.subject,
        body_text=draft.body,
        body_html=None,
        attachment_path=attachment,
        password_override=password_override,
    )

    sent_record = {
        "sent_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "to_email": to_email,
        "provider_name": config.provider_name,
        "subject": draft.subject,
        "body": draft.body,
        "attachment_path": draft.attachment_path,
        "confirmed": bool(confirmed),
        "summary": draft.summary,
    }
    record_sent_complaint(sent_record, data_dir=data_dir)
    clear_pending_complaint(data_dir=data_dir)
    return sent_record
