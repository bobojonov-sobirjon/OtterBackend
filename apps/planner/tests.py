from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from .models import (
    FAQEntry,
    FCMDevice,
    HelpRequest,
    MatrixBlockSetting,
    NotificationDelivery,
    Task,
    UserNotification,
)
from .notifications import send_task_reminder
from .services import complete_task_with_repeat, reassign_matrix_tasks, snooze_reminder


class PlannerBacklogTests(TestCase):
    """Проверки критической backend-логики из мобильного ТЗ."""

    def setUp(self):
        """Создаёт пользователя и авторизованный API client."""
        self.user = get_user_model().objects.create_user(
            email="planner@example.com",
            password="StrongPassword123!",
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_recurring_complete_is_idempotent(self):
        """Повторный complete не должен создавать вторую следующую задачу."""
        task = Task.objects.create(
            user=self.user,
            title="Ежедневная задача",
            due_at=timezone.now() + timedelta(hours=1),
            repeat_unit=Task.RepeatUnit.DAY,
            repeat_interval=1,
        )
        completed, first_next = complete_task_with_repeat(task)
        completed_again, second_next = complete_task_with_repeat(completed)

        self.assertTrue(completed_again.is_completed)
        self.assertIsNotNone(first_next)
        self.assertEqual(first_next.id, second_next.id)
        self.assertEqual(Task.objects.filter(parent_task=task).count(), 1)

    def test_create_recurring_single_row_with_series_id(self):
        """Create recurring → exactly one row + series_id, no pre-generated future."""
        due = timezone.now() + timedelta(days=1)
        response = self.client.post(
            "/api/v1/tasks/",
            {
                "title": "Har kuni",
                "due_at": due.isoformat(),
                "repeat_unit": "day",
                "repeat_interval": 1,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertIsNotNone(response.data.get("series_id"))
        self.assertEqual(
            Task.objects.filter(user=self.user, title="Har kuni").count(),
            1,
        )

    def test_complete_api_returns_nested_next_task(self):
        """POST /complete/ must include full next_task for recurring tasks."""
        due = timezone.now().replace(microsecond=0) + timedelta(days=1)
        create = self.client.post(
            "/api/v1/tasks/",
            {
                "title": "Spawn test",
                "due_at": due.isoformat(),
                "repeat_unit": "day",
                "repeat_interval": 1,
                "priority": "high",
            },
            format="json",
        )
        self.assertEqual(create.status_code, 201)
        task_id = create.data["id"]
        series_id = create.data["series_id"]

        complete = self.client.post(f"/api/v1/tasks/{task_id}/complete/")
        self.assertEqual(complete.status_code, 200)
        self.assertTrue(complete.data["is_completed"])
        self.assertIn("next_task", complete.data)
        next_task = complete.data["next_task"]
        self.assertIsNotNone(next_task)
        self.assertFalse(next_task["is_completed"])
        self.assertEqual(next_task["series_id"], series_id)
        self.assertEqual(next_task["title"], "Spawn test")
        self.assertEqual(next_task["priority"], "high")
        self.assertNotEqual(next_task["id"], task_id)
        # next due = +1 day
        self.assertIsNotNone(next_task["due_at"])
        self.assertEqual(
            Task.objects.filter(user=self.user, series_id=series_id).count(),
            2,
        )

    def test_delete_scope_series(self):
        """DELETE ?scope=series removes all occurrences with same series_id."""
        due = timezone.now() + timedelta(days=1)
        create = self.client.post(
            "/api/v1/tasks/",
            {
                "title": "Series del",
                "due_at": due.isoformat(),
                "repeat_unit": "week",
                "repeat_interval": 1,
            },
            format="json",
        )
        task_id = create.data["id"]
        series_id = create.data["series_id"]
        self.client.post(f"/api/v1/tasks/{task_id}/complete/")
        self.assertEqual(
            Task.objects.filter(user=self.user, series_id=series_id).count(),
            2,
        )
        deleted = self.client.delete(f"/api/v1/tasks/{task_id}/?scope=series")
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(deleted.data["scope"], "series")
        self.assertEqual(
            Task.objects.filter(user=self.user, series_id=series_id).count(),
            0,
        )

    def test_matrix_rules_reassign_task(self):
        """Комбинация overdue + high переносит задачу в первый блок."""
        MatrixBlockSetting.objects.create(
            user=self.user,
            block=Task.MatrixBlock.URGENT_IMPORTANT,
            title="Срочно и важно",
            allowed_priorities=[Task.Priority.HIGH],
            date_filter="overdue",
        )
        task = Task.objects.create(
            user=self.user,
            title="Просроченная важная",
            due_at=timezone.now() - timedelta(hours=1),
            priority=Task.Priority.HIGH,
            matrix_block=Task.MatrixBlock.NOT_URGENT_NOT_IMPORTANT,
        )

        self.assertEqual(reassign_matrix_tasks(self.user), 1)
        task.refresh_from_db()
        self.assertEqual(task.matrix_block, Task.MatrixBlock.URGENT_IMPORTANT)

    def test_snooze_resets_delivery(self):
        """Snooze переносит reminder и разрешает повторную отправку."""
        old_time = timezone.now() - timedelta(minutes=1)
        task = Task.objects.create(
            user=self.user,
            title="Напоминание",
            reminder_at=old_time,
            reminder_delivered_at=timezone.now(),
        )
        task = snooze_reminder(task, 10)

        self.assertIsNone(task.reminder_delivered_at)
        self.assertGreater(task.reminder_at, timezone.now())

    def test_past_due_with_offset_zero_does_not_schedule_instant_reminder(self):
        """Дата без времени / прошедший срок + «в момент срока» не должен слать пуш сразу."""
        past_due = timezone.now() - timedelta(days=1)
        response = self.client.post(
            "/api/v1/tasks/",
            {
                "title": "Без мгновенного пуша",
                "due_at": past_due.isoformat(),
                "is_all_day": True,
                "reminder_offset_minutes": 0,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertIsNone(response.data.get("reminder_at"))
        task = Task.objects.get(id=response.data["id"])
        self.assertIsNone(task.reminder_at)

    def test_device_registration_is_upsert(self):
        """Одинаковый device_id обновляет token, а не создаёт дубль."""
        payload = {
            "token": "token-one",
            "device_id": "phone-1",
            "name": "Pixel",
            "platform": "android",
            "app_version": "1.0.0",
        }
        first = self.client.post("/api/v1/devices/", payload, format="json")
        self.assertEqual(first.status_code, 201)

        payload["token"] = "token-two"
        second = self.client.post("/api/v1/devices/", payload, format="json")
        self.assertEqual(second.status_code, 200)
        self.assertEqual(FCMDevice.objects.filter(user=self.user).count(), 1)
        self.assertEqual(FCMDevice.objects.get(user=self.user).token, "token-two")

    def test_faq_search(self):
        """FAQ search фильтрует вопрос и ответ."""
        FAQEntry.objects.create(
            question="Как создать задачу?",
            answer="Нажмите плюс.",
        )
        FAQEntry.objects.create(
            question="Как оплатить?",
            answer="Откройте Премиум.",
        )
        response = self.client.get("/api/v1/help/?search=оплатить")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["question"], "Как оплатить?")

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        SUPPORT_EMAIL="nab1985nab@gmail.com",
        DEFAULT_FROM_EMAIL="no-reply@ottertime.ru",
    )
    def test_help_request_sends_support_email(self):
        """POST /help/ сохраняет тикет и шлёт письмо на SUPPORT_EMAIL."""
        from django.core import mail

        response = self.client.post(
            "/api/v1/help/",
            {"message": "Не работает напоминание"},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(HelpRequest.objects.filter(user=self.user).count(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["nab1985nab@gmail.com"])
        self.assertIn("Не работает напоминание", mail.outbox[0].body)
        self.assertIn(self.user.email, mail.outbox[0].body)

    @patch("apps.planner.notifications.messaging.send", return_value="message-1")
    @patch("apps.planner.notifications.get_firebase_app", return_value=object())
    def test_fcm_reminder_delivery(self, firebase_app_mock, send_mock):
        """FCM отправка создаёт delivery и отмечает reminder доставленным."""
        device = FCMDevice.objects.create(
            user=self.user,
            token="push-token",
            device_id="phone-fcm",
            platform=FCMDevice.Platform.ANDROID,
        )
        task = Task.objects.create(
            user=self.user,
            title="Push задача",
            reminder_at=timezone.now() - timedelta(seconds=1),
        )

        result = send_task_reminder(task)

        self.assertEqual(result["sent"], 1)
        task.refresh_from_db()
        self.assertIsNotNone(task.reminder_delivered_at)
        delivery = NotificationDelivery.objects.get(task=task, device=device)
        self.assertEqual(delivery.status, NotificationDelivery.Status.SENT)
        self.assertEqual(delivery.message_id, "message-1")
        send_mock.assert_called_once()
        inbox = UserNotification.objects.get(user=self.user, task=task)
        self.assertEqual(inbox.type, UserNotification.Type.TASK_REMINDER)
        self.assertFalse(inbox.is_read)
        self.assertEqual(inbox.data.get("notification_id"), str(inbox.id))

    def test_notifications_list_only_own(self):
        """GET /notifications/ faqat joriy user notificationlarini qaytaradi."""
        other = get_user_model().objects.create_user(
            email="other@example.com",
            password="StrongPassword123!",
        )
        mine = UserNotification.objects.create(
            user=self.user,
            type=UserNotification.Type.SYSTEM,
            title="Mening",
            body="ok",
        )
        UserNotification.objects.create(
            user=other,
            type=UserNotification.Type.SYSTEM,
            title="Boshqa",
            body="no",
        )

        response = self.client.get("/api/v1/notifications/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["unread_count"], 1)
        self.assertEqual(response.data["results"][0]["id"], mine.id)
        self.assertEqual(response.data["results"][0]["title"], "Mening")

        unread = self.client.get("/api/v1/notifications/unread-count/")
        self.assertEqual(unread.status_code, 200)
        self.assertEqual(unread.data["unread_count"], 1)

        read = self.client.post(f"/api/v1/notifications/{mine.id}/read/")
        self.assertEqual(read.status_code, 200)
        self.assertTrue(read.data["is_read"])

        unread2 = self.client.get("/api/v1/notifications/unread-count/")
        self.assertEqual(unread2.data["unread_count"], 0)

    def test_inbox_created_without_fcm_devices(self):
        """Qurilma bo‘lmasa ham in-app notification yaratiladi."""
        task = Task.objects.create(
            user=self.user,
            title="Inbox only",
            reminder_at=timezone.now() - timedelta(seconds=1),
        )
        with patch("apps.planner.notification_service._ws_send") as ws_mock:
            result = send_task_reminder(task)
        self.assertEqual(result.get("inbox"), 1)
        task.refresh_from_db()
        self.assertIsNotNone(task.reminder_delivered_at)
        self.assertEqual(
            UserNotification.objects.filter(user=self.user, task=task).count(),
            1,
        )
        ws_mock.assert_called()
        payload = ws_mock.call_args[0][1]
        self.assertEqual(payload["event"], "task.reminder")
        self.assertEqual(payload["notification"]["type"], "task_reminder")

    def test_multiple_attachments_upload(self):
        """POST /attachments/ bir so‘rovda bir nechta fayl qabul qiladi."""
        from django.core.files.uploadedfile import SimpleUploadedFile

        from .models import TaskAttachment

        task = Task.objects.create(user=self.user, title="Faylli vazifa")
        response = self.client.post(
            f"/api/v1/tasks/{task.id}/attachments/",
            {
                "files": [
                    SimpleUploadedFile("a.txt", b"one", content_type="text/plain"),
                    SimpleUploadedFile("b.txt", b"two", content_type="text/plain"),
                ]
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["count"], 2)
        self.assertEqual(len(response.data["attachments"]), 2)
        self.assertEqual(TaskAttachment.objects.filter(task=task).count(), 2)
        names = {item["original_name"] for item in response.data["attachments"]}
        self.assertEqual(names, {"a.txt", "b.txt"})

    def test_create_task_with_xlsx_as_image_field(self):
        """Excel sent as `image` must not fail create — becomes attachment."""
        from django.core.files.uploadedfile import SimpleUploadedFile

        from .models import TaskAttachment

        xlsx = SimpleUploadedFile(
            "costs.xlsx",
            b"PK\x03\x04fake-xlsx",
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response = self.client.post(
            "/api/v1/tasks/",
            {"title": "Excel vazifa", "image": xlsx},
            format="multipart",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["title"], "Excel vazifa")
        self.assertFalse(response.data.get("image"))
        self.assertEqual(len(response.data["attachments"]), 1)
        self.assertEqual(response.data["attachments"][0]["original_name"], "costs.xlsx")
        task_id = response.data["id"]
        self.assertEqual(TaskAttachment.objects.filter(task_id=task_id).count(), 1)

    def test_public_windows_and_mobile_app_apis(self):
        """GET /api/app/windows and /api/app/mobile are public and admin-driven."""
        from django.core.files.uploadedfile import SimpleUploadedFile

        from .models import ApplicationSettings

        anon = APIClient()
        settings_obj = ApplicationSettings.load()
        settings_obj.windows_version = "1.2.0"
        settings_obj.windows_force_update = True
        settings_obj.windows_installer = SimpleUploadedFile(
            "OtterSetup.exe",
            b"MZ-fake-exe",
            content_type="application/octet-stream",
        )
        settings_obj.rustore_url = "https://www.rustore.ru/catalog/app/com.otter.app"
        settings_obj.google_play_url = ""
        settings_obj.app_store_url = ""
        settings_obj.save()

        windows = anon.get("/api/app/windows")
        self.assertEqual(windows.status_code, 200)
        self.assertEqual(windows.data["version"], "1.2.0")
        self.assertTrue(windows.data["force_update"])
        self.assertIsNotNone(windows.data["download_url"])
        self.assertIn("OtterSetup", windows.data["download_url"])

        mobile = anon.get("/api/app/mobile")
        self.assertEqual(mobile.status_code, 200)
        self.assertEqual(
            mobile.data["rustore"],
            "https://www.rustore.ru/catalog/app/com.otter.app",
        )
        self.assertIsNone(mobile.data["google_play"])
        self.assertIsNone(mobile.data["app_store"])

        # Immediate reflection after admin change
        settings_obj.windows_version = "1.3.0"
        settings_obj.windows_force_update = False
        settings_obj.google_play_url = "https://play.google.com/store/apps/details?id=com.otter.app"
        settings_obj.save()

        windows2 = anon.get("/api/app/windows")
        self.assertEqual(windows2.data["version"], "1.3.0")
        self.assertFalse(windows2.data["force_update"])
        mobile2 = anon.get("/api/app/mobile")
        self.assertEqual(
            mobile2.data["google_play"],
            "https://play.google.com/store/apps/details?id=com.otter.app",
        )
