"""
SMTP email helper. No-op (logs) when SMTP_HOST is not configured.
"""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr
from typing import Optional

from ..core.config import settings

logger = logging.getLogger("portus.email")


def smtp_configured() -> bool:
    return bool(settings.SMTP_HOST and settings.SMTP_FROM)


def _from_header(display_name: Optional[str] = None) -> str:
    address = (settings.SMTP_FROM or "").strip()
    name = (display_name or settings.SMTP_FROM_NAME or "").strip()
    if name and address:
        return formataddr((name, address))
    return address


def send_email(
    *,
    to: str,
    subject: str,
    text_body: str,
    html_body: Optional[str] = None,
    from_name: Optional[str] = None,
) -> bool:
    if not smtp_configured():
        logger.info("SMTP not configured — skip email to %s (%s)", to, subject)
        return False
    if not to or "@" not in to:
        return False

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = _from_header(from_name)
    msg["To"] = to
    msg.set_content(text_body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")

    try:
        if settings.SMTP_SSL:
            context = ssl.create_default_context()
            with smtplib.SMTP_SSL(
                settings.SMTP_HOST, settings.SMTP_PORT, context=context, timeout=20
            ) as server:
                if settings.SMTP_USER and settings.SMTP_PASSWORD:
                    server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
                server.send_message(msg)
        else:
            with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=20) as server:
                server.ehlo()
                if settings.SMTP_TLS:
                    context = ssl.create_default_context()
                    server.starttls(context=context)
                    server.ehlo()
                if settings.SMTP_USER and settings.SMTP_PASSWORD:
                    server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
                server.send_message(msg)
        logger.info("Email sent to %s (%s)", to, subject)
        return True
    except Exception as exc:
        logger.error("Failed to send email to %s: %s", to, exc)
        return False
