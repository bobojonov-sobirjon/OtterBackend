"""Email helpers for planner (support / help center)."""

from __future__ import annotations

import logging

from django.conf import settings
from django.core.mail import EmailMessage

logger = logging.getLogger(__name__)


def support_recipient_list() -> list[str]:
    """
    SUPPORT_EMAIL from env (comma-separated), fallback nab1985nab@gmail.com.
    """
    raw = (getattr(settings, "SUPPORT_EMAIL", "") or "").strip()
    if not raw:
        return ["nab1985nab@gmail.com"]
    return [part.strip() for part in raw.split(",") if part.strip()]


def send_help_request_email(ticket, *, request=None) -> bool:
    """
    Notify support inbox about a new «Написать нам» ticket.
    Does not fail the API if SMTP is down — logs and returns False.
    """
    recipients = support_recipient_list()
    if not recipients:
        logger.warning("SUPPORT_EMAIL empty — skip help-request mail ticket=%s", ticket.id)
        return False

    user = ticket.user
    user_email = getattr(user, "email", "") or ""
    first = (getattr(user, "first_name", "") or "").strip()
    last = (getattr(user, "last_name", "") or "").strip()
    full_name = f"{first} {last}".strip() or "—"
    subject = f"[Otter] Сообщение в поддержку #{ticket.id}"
    lines = [
        f"Новое сообщение из «Написать нам» (ticket #{ticket.id}).",
        "",
        f"Пользователь ID: {user.id}",
        f"Email: {user_email or '—'}",
        f"Имя: {full_name}",
        f"Создано: {ticket.created_at}",
        "",
        "Сообщение:",
        ticket.message or "(пусто)",
    ]

    screenshot_url = None
    if ticket.screenshot:
        try:
            if request is not None:
                screenshot_url = request.build_absolute_uri(ticket.screenshot.url)
            else:
                screenshot_url = ticket.screenshot.url
        except Exception:
            screenshot_url = None
    if screenshot_url:
        lines.extend(["", f"Скриншот: {screenshot_url}"])

    body = "\n".join(lines)
    try:
        message = EmailMessage(
            subject=subject,
            body=body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=recipients,
            reply_to=[user_email] if user_email else None,
        )
        message.send(fail_silently=False)
        return True
    except Exception:
        logger.exception(
            "Help request email failed ticket=%s recipients=%s",
            ticket.id,
            recipients,
        )
        return False
