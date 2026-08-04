"""WebSocket consumer: real-time user notifications."""

from __future__ import annotations

import json

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from .notification_service import unread_count_for, user_notifications_group


class NotificationConsumer(AsyncJsonWebsocketConsumer):
    """
    Auth via TokenAuthMiddleware (path token or ?token=JWT).
    Group: user_{id}. Client may send {"event":"ping"} → {"event":"pong"}.
    """

    group_name: str | None = None

    async def send_json(self, content, close=False):
        """UTF-8 JSON so Cyrillic titles are readable (not \\uXXXX)."""
        await self.send(
            text_data=json.dumps(content, ensure_ascii=False, separators=(",", ":")),
            close=close,
        )

    async def connect(self):
        user = self.scope.get("user")
        if user is None or not getattr(user, "is_authenticated", False):
            await self.close(code=4401)
            return

        self.group_name = user_notifications_group(user.id)
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

        # Flush due reminders → inbox (+ WS created events) for this user.
        def _flush_and_count():
            from .notifications import dispatch_due_task_reminders

            dispatch_due_task_reminders(limit=100, user=user)
            return unread_count_for(user)

        count = await database_sync_to_async(_flush_and_count)()
        await self.send_json({"event": "unread_count", "unread_count": count})

    async def disconnect(self, code):
        if self.group_name:
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def receive_json(self, content, **kwargs):
        event = (content or {}).get("event") or (content or {}).get("type")
        if event in {"ping", "heartbeat"}:
            await self.send_json({"event": "pong"})

    async def notification_event(self, event):
        """Handler for channel_layer group_send type=notification.event."""
        payload = event.get("payload") or {}
        await self.send_json(payload)
