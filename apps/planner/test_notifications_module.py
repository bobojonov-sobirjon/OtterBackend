from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.test import TransactionTestCase, override_settings
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from channels.testing import WebsocketCommunicator

from config.asgi import get_websocket_application

from .models import UserNotification
from .notification_service import (
    MAX_NOTIFICATIONS_PER_USER,
    NotificationService,
    unread_count_for,
)


@override_settings(
    DEBUG=True,
    CHANNEL_LAYERS={"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}},
    ALLOWED_HOSTS=["*", "testserver", "localhost"],
)
class NotificationsModuleTests(TransactionTestCase):
    """REST + retention + WS contract for Notifications module."""

    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(
            email="notif@example.com",
            password="StrongPassword123!",
        )
        self.other = User.objects.create_user(
            email="other-notif@example.com",
            password="StrongPassword123!",
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_create_and_trim_keeps_last_20(self):
        for i in range(MAX_NOTIFICATIONS_PER_USER + 5):
            NotificationService.create(
                user=self.user,
                type="system",
                title=f"N{i}",
                body="x",
                broadcast=False,
            )
        self.assertEqual(
            UserNotification.objects.filter(user=self.user).count(),
            MAX_NOTIFICATIONS_PER_USER,
        )
        titles = list(
            UserNotification.objects.filter(user=self.user)
            .order_by("-created_at", "-id")
            .values_list("title", flat=True)
        )
        self.assertEqual(titles[0], f"N{MAX_NOTIFICATIONS_PER_USER + 4}")
        self.assertNotIn("N0", titles)

    def test_get_by_id_auto_marks_read(self):
        n = NotificationService.create(
            user=self.user,
            type="system",
            title="Auto read",
            broadcast=False,
        )
        self.assertFalse(n.is_read)
        response = self.client.get(f"/api/v1/notifications/{n.id}/")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["is_read"])
        self.assertIsNotNone(response.data["read_at"])
        n.refresh_from_db()
        self.assertTrue(n.is_read)
        self.assertEqual(unread_count_for(self.user), 0)

    def test_read_all_and_unread_count(self):
        for i in range(3):
            NotificationService.create(
                user=self.user,
                type="system",
                title=f"U{i}",
                broadcast=False,
            )
        count = self.client.get("/api/v1/notifications/unread-count/")
        self.assertEqual(count.data["unread_count"], 3)

        read_all = self.client.post("/api/v1/notifications/read-all/")
        self.assertEqual(read_all.status_code, 200)
        self.assertEqual(read_all.data["updated"], 3)
        self.assertEqual(read_all.data["unread_count"], 0)
        self.assertEqual(unread_count_for(self.user), 0)

    def test_permission_other_user_404(self):
        n = NotificationService.create(
            user=self.other,
            type="system",
            title="Secret",
            broadcast=False,
        )
        response = self.client.get(f"/api/v1/notifications/{n.id}/")
        self.assertEqual(response.status_code, 404)
        delete = self.client.delete(f"/api/v1/notifications/{n.id}/")
        self.assertEqual(delete.status_code, 404)

    def test_list_alias_api_notifications(self):
        NotificationService.create(
            user=self.user,
            type="system",
            title="Alias",
            broadcast=False,
        )
        response = self.client.get("/api/notifications/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertIn("unread_count", response.data)
        self.assertEqual(response.data["results"][0]["title"], "Alias")
        self.assertIsInstance(response.data["results"][0]["data"], dict)

    def test_websocket_connect_and_receive_created(self):
        token = str(RefreshToken.for_user(self.user).access_token)

        async def _run():
            from config.asgi import get_websocket_application

            communicator = WebsocketCommunicator(
                get_websocket_application(),
                f"/ws/notifications/?token={token}",
            )
            connected, close_code = await communicator.connect()
            self.assertTrue(connected, msg=f"WS connect failed code={close_code}")
            hello = await communicator.receive_json_from(timeout=2)
            self.assertEqual(hello["event"], "unread_count")

            NotificationService.create(
                user=self.user,
                type="system",
                title="Live",
                body="hello",
                data={"foo": "bar"},
            )
            import asyncio

            await asyncio.sleep(0.05)
            event = await communicator.receive_json_from(timeout=2)
            self.assertEqual(event["event"], "notification.created")
            self.assertEqual(event["notification"]["title"], "Live")
            self.assertEqual(event["notification"]["data"]["foo"], "bar")
            self.assertGreaterEqual(event["unread_count"], 1)

            await communicator.send_json_to({"event": "ping"})
            pong = await communicator.receive_json_from(timeout=2)
            self.assertEqual(pong["event"], "pong")
            await communicator.disconnect()

        async_to_sync(_run)()

    def test_websocket_rejects_anonymous(self):
        async def _run():
            from config.asgi import get_websocket_application

            communicator = WebsocketCommunicator(
                get_websocket_application(),
                "/ws/notifications/",
            )
            connected, code = await communicator.connect()
            self.assertFalse(connected)
            self.assertEqual(code, 4401)

        async_to_sync(_run)()
