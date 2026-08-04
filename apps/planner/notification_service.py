"""In-app notifications: create, retention (max 20), mark-read, WS broadcast."""

from __future__ import annotations

import json
import logging
from typing import Any

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import transaction
from django.utils import timezone

from .models import Task, UserNotification


logger = logging.getLogger(__name__)

MAX_NOTIFICATIONS_PER_USER = 20


def user_notifications_group(user_id: int) -> str:
    return f"user_{user_id}"


def stringify_data(data: Any) -> dict[str, str]:
    """Client contract: data is Record<string, string>."""
    if not data:
        return {}
    if not isinstance(data, dict):
        return {"value": str(data)}
    out: dict[str, str] = {}
    for key, value in data.items():
        if value is None:
            out[str(key)] = ""
        elif isinstance(value, (dict, list)):
            out[str(key)] = json.dumps(value, ensure_ascii=False)
        else:
            out[str(key)] = str(value)
    return out


# Distinct WS event names so clients can handle alarms vs inbox inserts.
WS_EVENT_BY_TYPE = {
    UserNotification.Type.TASK_REMINDER: "task.reminder",
    UserNotification.Type.TASK_ASSIGNED: "task.assigned",
    UserNotification.Type.TASK_UPDATED: "task.updated",
    UserNotification.Type.TASK_COMPLETED: "task.completed",
    UserNotification.Type.SYSTEM: "notification.created",
    UserNotification.Type.PREMIUM: "notification.created",
}


def ws_event_for_type(notification_type: str, *, created: bool = True) -> str:
    """
    Map notification.type → WebSocket `event`.

    Task reminders use `task.reminder` (budilnik), not `notification.created`.
    """
    key = str(notification_type or "")
    if key == UserNotification.Type.TASK_REMINDER:
        return "task.reminder"
    if not created:
        return "notification.updated"
    return WS_EVENT_BY_TYPE.get(key, "notification.created")


def serialize_notification(notification: UserNotification) -> dict:
    """NotificationItem JSON (REST + WS)."""
    return {
        "id": notification.id,
        "type": notification.type,
        "title": notification.title,
        "body": notification.body or "",
        "data": stringify_data(notification.data),
        "task": notification.task_id,
        "is_read": bool(notification.is_read),
        "read_at": notification.read_at.isoformat() if notification.read_at else None,
        "created_at": notification.created_at.isoformat() if notification.created_at else None,
    }


def unread_count_for(user) -> int:
    return UserNotification.objects.filter(user=user, is_read=False).count()


def _ws_send_now(user_id: int, payload: dict) -> None:
    """Publish to channel layer immediately (call after DB commit)."""
    from concurrent.futures import ThreadPoolExecutor

    channel_layer = get_channel_layer()
    if channel_layer is None:
        return
    group = user_notifications_group(user_id)
    message = {"type": "notification.event", "payload": payload}

    def _publish() -> None:
        async_to_sync(channel_layer.group_send)(group, message)

    try:
        _publish()
    except RuntimeError:
        # Inside a running event loop: publish from a worker thread.
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(_publish).result(timeout=5)
        except Exception:
            logger.exception("WS notification broadcast failed user_id=%s", user_id)
    except Exception:
        logger.exception("WS notification broadcast failed user_id=%s", user_id)


def _ws_send(user_id: int, payload: dict) -> None:
    """
    Push JSON event to all WS connections of this user.

    Always defer until the outermost DB transaction commits so clients never
    receive an event for a rolled-back / not-yet-visible notification.
    """
    transaction.on_commit(lambda: _ws_send_now(user_id, payload))


def trim_user_notifications(user_id: int, *, keep: int = MAX_NOTIFICATIONS_PER_USER) -> int:
    """Hard-delete oldest notifications beyond `keep` (latest N retained)."""
    keep_ids = list(
        UserNotification.objects.filter(user_id=user_id)
        .order_by("-created_at", "-id")
        .values_list("id", flat=True)[:keep]
    )
    qs = UserNotification.objects.filter(user_id=user_id)
    if keep_ids:
        qs = qs.exclude(id__in=keep_ids)
    deleted, _ = qs.delete()
    return int(deleted or 0)


class NotificationService:
    """Internal API for creating and syncing user notifications."""

    MAX = MAX_NOTIFICATIONS_PER_USER

    @classmethod
    @transaction.atomic
    def create(
        cls,
        *,
        user,
        type: str,
        title: str,
        body: str = "",
        data: dict | None = None,
        task: Task | int | None = None,
        broadcast: bool = True,
    ) -> UserNotification:
        """
        Insert notification, trim to last 20, optionally broadcast WS.
        `data` is stored as JSON; clients receive stringified keys/values.
        """
        task_obj = None
        if isinstance(task, Task):
            task_obj = task
        elif task is not None:
            task_obj = Task.objects.filter(pk=task, user=user).first()

        payload_data = dict(data or {})
        notification = UserNotification.objects.create(
            user=user,
            task=task_obj,
            type=str(type)[:32],
            title=title[:255],
            body=body or "",
            data=payload_data,
            is_read=False,
        )
        # Embed id for clients / FCM deeplinks.
        if "notification_id" not in notification.data:
            notification.data = {
                **payload_data,
                "notification_id": str(notification.id),
            }
            notification.save(update_fields=["data"])

        trim_user_notifications(user.id, keep=cls.MAX)
        notification.refresh_from_db()

        if broadcast:
            _ws_send(
                user.id,
                {
                    "event": ws_event_for_type(notification.type, created=True),
                    "notification": serialize_notification(notification),
                    "unread_count": unread_count_for(user),
                },
            )
        return notification

    @classmethod
    @transaction.atomic
    def mark_read(
        cls,
        notification: UserNotification,
        *,
        broadcast: bool = True,
    ) -> UserNotification:
        """Idempotent mark-as-read."""
        if not notification.is_read:
            notification.is_read = True
            notification.read_at = timezone.now()
            notification.save(update_fields=["is_read", "read_at"])
            if broadcast:
                _ws_send(
                    notification.user_id,
                    {
                        "event": "notification.updated",
                        "notification": serialize_notification(notification),
                        "unread_count": unread_count_for(notification.user),
                    },
                )
        return notification

    @classmethod
    @transaction.atomic
    def mark_all_read(cls, user, *, broadcast: bool = True) -> int:
        now = timezone.now()
        updated = UserNotification.objects.filter(user=user, is_read=False).update(
            is_read=True,
            read_at=now,
        )
        if broadcast and updated:
            _ws_send(
                user.id,
                {"event": "notifications.read_all", "unread_count": 0},
            )
        return int(updated)

    @classmethod
    @transaction.atomic
    def delete(
        cls,
        notification: UserNotification,
        *,
        broadcast: bool = True,
    ) -> int:
        user = notification.user
        notification_id = notification.id
        notification.delete()
        if broadcast:
            _ws_send(
                user.id,
                {
                    "event": "notification.deleted",
                    "id": notification_id,
                    "unread_count": unread_count_for(user),
                },
            )
        return notification_id
