from datetime import datetime, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from .models import (
    AppSettings,
    FAQEntry,
    FCMDevice,
    HelpRequest,
    MatrixBlockSetting,
    NotificationDelivery,
    Task,
    UserNotification,
)
from .notifications import send_task_reminder
from .services import (
    complete_task_with_repeat,
    next_weekday_occurrence,
    reassign_matrix_tasks,
    snooze_reminder,
)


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

    @patch("apps.planner.serializers.resolve_user_timezone")
    def test_naive_due_at_uses_user_timezone_not_moscow(self, tz_mock):
        """22:30 without offset must mean user's timezone (Tashkent), not Europe/Moscow."""
        from zoneinfo import ZoneInfo

        tz_mock.return_value = ZoneInfo("Asia/Tashkent")
        response = self.client.post(
            "/api/v1/tasks/",
            {
                "title": "TZ wall clock",
                "due_at": "2027-09-01T22:30:00",
                "reminder_offset_minutes": 0,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertIn("+05:00", response.data["due_at"])
        self.assertIn("22:30:00", response.data["due_at"])

        task = Task.objects.get(id=response.data["id"])
        utc = task.due_at.astimezone(ZoneInfo("UTC"))
        self.assertEqual(utc.hour, 17)
        self.assertEqual(utc.minute, 30)
        self.assertEqual(task.reminder_at, task.due_at)

    @patch("apps.planner.notifications.messaging.send", return_value="message-reschedule")
    @patch("apps.planner.notifications.get_firebase_app", return_value=object())
    def test_reschedule_due_resets_reminder_and_can_fire_again(
        self, firebase_app_mock, send_mock
    ):
        """После первого пуша сдвиг due_at на +2 мин должен снова запланировать reminder."""
        FCMDevice.objects.create(
            user=self.user,
            token="push-token-reschedule",
            device_id="phone-reschedule",
            platform=FCMDevice.Platform.ANDROID,
        )
        due = timezone.now() + timedelta(minutes=3)
        created = self.client.post(
            "/api/v1/tasks/",
            {
                "title": "Сдвиг на 2 минуты",
                "due_at": due.isoformat(),
                "reminder_offset_minutes": 0,
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        task_id = created.data["id"]
        task = Task.objects.get(id=task_id)
        self.assertEqual(task.reminder_at, task.due_at)

        send_task_reminder(task)
        task.refresh_from_db()
        self.assertIsNotNone(task.reminder_delivered_at)
        self.assertEqual(send_mock.call_count, 1)
        self.assertEqual(
            NotificationDelivery.objects.get(task=task).status,
            NotificationDelivery.Status.SENT,
        )

        stale_reminder = task.reminder_at
        new_due = due + timedelta(minutes=2)
        patched = self.client.patch(
            f"/api/v1/tasks/{task_id}/",
            {
                "due_at": new_due.isoformat(),
                "reminder_offset_minutes": 0,
                "reminder_at": stale_reminder.isoformat(),
            },
            format="json",
        )
        self.assertEqual(patched.status_code, 200, patched.data)
        task.refresh_from_db()
        self.assertIsNone(task.reminder_delivered_at)
        self.assertAlmostEqual(
            task.reminder_at,
            new_due,
            delta=timedelta(seconds=2),
        )
        self.assertEqual(
            NotificationDelivery.objects.get(task=task).status,
            NotificationDelivery.Status.PENDING,
        )

        task.reminder_at = timezone.now() - timedelta(seconds=1)
        task.save(update_fields=["reminder_at"])
        result = send_task_reminder(task)
        self.assertEqual(result["sent"], 1)
        self.assertEqual(send_mock.call_count, 2)

    def test_patch_due_only_moves_reminder_from_offset(self):
        """Календарный drag: только due_at — reminder_at пересчитывается с offset."""
        due = timezone.now() + timedelta(minutes=10)
        created = self.client.post(
            "/api/v1/tasks/",
            {
                "title": "Только due",
                "due_at": due.isoformat(),
                "reminder_offset_minutes": 0,
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        task_id = created.data["id"]
        Task.objects.filter(id=task_id).update(reminder_delivered_at=timezone.now())

        new_due = due + timedelta(minutes=2)
        patched = self.client.patch(
            f"/api/v1/tasks/{task_id}/",
            {"due_at": new_due.isoformat()},
            format="json",
        )
        self.assertEqual(patched.status_code, 200, patched.data)
        self.assertIsNone(patched.data.get("reminder_delivered_at"))
        task = Task.objects.get(id=task_id)
        self.assertIsNone(task.reminder_delivered_at)
        self.assertAlmostEqual(task.reminder_at, new_due, delta=timedelta(seconds=2))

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

    @patch("apps.planner.notifications.send_task_reminder")
    def test_reminders_due_returns_list_before_delivery(self, send_mock):
        """GET /reminders/due/ — массив с task_id; snapshot до FCM dispatch."""
        send_mock.return_value = {"sent": 0, "failed": 0, "skipped": 0, "inbox": 1}
        task = Task.objects.create(
            user=self.user,
            title="Пора показать",
            reminder_at=timezone.now() - timedelta(seconds=5),
        )

        response = self.client.get("/api/v1/reminders/due/")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIsInstance(response.data, list)
        self.assertEqual(len(response.data), 1)
        row = response.data[0]
        self.assertEqual(row["id"], task.id)
        self.assertEqual(row["task_id"], task.id)
        self.assertEqual(row["task"], task.id)
        self.assertEqual(row["title"], "Пора показать")
        send_mock.assert_called()

    def test_reminders_ack_drops_from_due(self):
        """После ack задача больше не попадает в due-список."""
        task = Task.objects.create(
            user=self.user,
            title="Ack me",
            reminder_at=timezone.now() - timedelta(seconds=5),
        )
        with patch(
            "apps.planner.notifications.dispatch_due_task_reminders",
            return_value={},
        ):
            due = self.client.get("/api/v1/reminders/due/")
        self.assertEqual(due.status_code, 200)
        self.assertEqual(len(due.data), 1)

        ack = self.client.post(f"/api/v1/reminders/{task.id}/ack/")
        self.assertEqual(ack.status_code, 200, ack.data)
        task.refresh_from_db()
        self.assertIsNotNone(task.reminder_delivered_at)

        with patch(
            "apps.planner.notifications.dispatch_due_task_reminders",
            return_value={},
        ):
            due2 = self.client.get("/api/v1/reminders/due/")
        self.assertEqual(due2.status_code, 200)
        self.assertEqual(due2.data, [])

    def test_clear_repeat_stops_spawning(self):
        """PATCH repeat_unit=none clears fields; complete no longer spawns next."""
        due = timezone.now() + timedelta(hours=2)
        task = Task.objects.create(
            user=self.user,
            title="Стоп повтор",
            due_at=due,
            repeat_unit=Task.RepeatUnit.DAY,
            repeat_interval=1,
            repeat_until=(timezone.localdate() + timedelta(days=30)),
            repeat_weekdays=[1, 2, 3],
        )
        _, next_task = complete_task_with_repeat(task)
        self.assertIsNotNone(next_task)
        next_id = next_task.id

        cleared = self.client.patch(
            f"/api/v1/tasks/{next_id}/",
            {"repeat_unit": "none"},
            format="json",
        )
        self.assertEqual(cleared.status_code, 200, cleared.data)
        self.assertEqual(cleared.data["repeat_unit"], "none")
        self.assertEqual(cleared.data.get("repeat_weekdays") or [], [])
        self.assertIsNone(cleared.data.get("repeat_until"))

        done = self.client.post(f"/api/v1/tasks/{next_id}/complete/")
        self.assertEqual(done.status_code, 200, done.data)
        self.assertIsNone(done.data.get("next_task"))

    def test_clear_repeat_on_parent_deletes_child(self):
        """Turning off repeat on parent removes already-spawned incomplete child."""
        from .services import ensure_series_id

        open_task = Task.objects.create(
            user=self.user,
            title="Открытая серия",
            due_at=timezone.now() + timedelta(hours=3),
            repeat_unit=Task.RepeatUnit.WEEK,
            repeat_interval=1,
            repeat_weekdays=[1, 3, 5],
        )
        series_id = ensure_series_id(open_task)
        child = Task.objects.create(
            user=self.user,
            title="Открытая серия",
            due_at=timezone.now() + timedelta(days=2),
            repeat_unit=Task.RepeatUnit.WEEK,
            repeat_interval=1,
            repeat_weekdays=[1, 3, 5],
            series_id=series_id,
            parent_task=open_task,
        )

        response = self.client.patch(
            f"/api/v1/tasks/{open_task.id}/",
            {"repeat_unit": "none"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(Task.objects.filter(id=child.id).exists())
        self.assertTrue(Task.objects.filter(id=open_task.id).exists())


class RepeatWeekdaysTests(TestCase):
    """Custom weekly recurrence: persist, serialize, spawn next matching weekday."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            email="weekdays@example.com",
            password="StrongPassword123!",
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        from apps.pomodoro.models import Sound

        notif, _ = Sound.objects.get_or_create(
            key="default",
            category=Sound.Category.NOTIFICATION,
            defaults={"title": "Default", "is_active": True},
        )
        comp, _ = Sound.objects.get_or_create(
            key="default",
            category=Sound.Category.COMPLETION,
            defaults={"title": "Default", "is_active": True},
        )
        AppSettings.objects.get_or_create(
            user=self.user,
            defaults={
                "notification_sound": notif,
                "completion_sound": comp,
                "timezone": "Europe/Moscow",
            },
        )

    def test_next_weekday_friday_to_monday(self):
        """Пн–Пт after Friday jumps to next Monday, same clock time."""
        friday = timezone.make_aware(datetime(2026, 9, 4, 10, 0, 0))
        nxt = next_weekday_occurrence(friday, [1, 2, 3, 4, 5], interval=1)
        self.assertEqual(nxt.date().isoformat(), "2026-09-07")
        self.assertEqual(nxt.hour, 10)
        self.assertEqual(nxt.isoweekday(), 1)

    def test_create_and_get_persists_weekdays(self):
        """POST Пн–Пт → GET returns the same [1,2,3,4,5]."""
        due = timezone.make_aware(datetime(2026, 9, 7, 9, 30, 0))
        created = self.client.post(
            "/api/v1/tasks/",
            {
                "title": "Будни",
                "due_at": due.isoformat(),
                "repeat_unit": "week",
                "repeat_interval": 1,
                "repeat_weekdays": [1, 2, 3, 4, 5],
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data["repeat_weekdays"], [1, 2, 3, 4, 5])
        task_id = created.data["id"]

        detail = self.client.get(f"/api/v1/tasks/{task_id}/")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.data["repeat_weekdays"], [1, 2, 3, 4, 5])
        self.assertEqual(detail.data["repeat_unit"], "week")

        listed = self.client.get("/api/v1/tasks/")
        self.assertEqual(listed.status_code, 200)
        rows = listed.data if isinstance(listed.data, list) else listed.data.get("results", [])
        match = next(item for item in rows if item["id"] == task_id)
        self.assertEqual(match["repeat_weekdays"], [1, 2, 3, 4, 5])

    def test_patch_persists_and_rejects_invalid(self):
        """PATCH stores sorted unique days; values outside 1–7 are 400."""
        due = timezone.now() + timedelta(days=1)
        created = self.client.post(
            "/api/v1/tasks/",
            {
                "title": "Patch weekdays",
                "due_at": due.isoformat(),
                "repeat_unit": "week",
                "repeat_interval": 1,
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data.get("repeat_weekdays") or [], [])
        task_id = created.data["id"]

        patched = self.client.patch(
            f"/api/v1/tasks/{task_id}/",
            {"repeat_weekdays": [5, 1, 1, 3]},
            format="json",
        )
        self.assertEqual(patched.status_code, 200, patched.data)
        self.assertEqual(patched.data["repeat_weekdays"], [1, 3, 5])

        bad = self.client.patch(
            f"/api/v1/tasks/{task_id}/",
            {"repeat_weekdays": [1, 8]},
            format="json",
        )
        self.assertEqual(bad.status_code, 400)

        to_daily = self.client.patch(
            f"/api/v1/tasks/{task_id}/",
            {"repeat_unit": "day"},
            format="json",
        )
        self.assertEqual(to_daily.status_code, 200, to_daily.data)
        self.assertEqual(to_daily.data["repeat_weekdays"], [])

    def test_complete_copies_weekdays_and_picks_next_day(self):
        """Complete copies repeat_weekdays onto next_task; Friday → next Monday."""
        friday = timezone.make_aware(datetime(2026, 9, 4, 11, 0, 0))
        created = self.client.post(
            "/api/v1/tasks/",
            {
                "title": "Пн Ср Пт",
                "due_at": friday.isoformat(),
                "repeat_unit": "week",
                "repeat_interval": 1,
                "repeat_weekdays": [1, 3, 5],
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        task_id = created.data["id"]
        series_id = created.data["series_id"]

        complete = self.client.post(f"/api/v1/tasks/{task_id}/complete/")
        self.assertEqual(complete.status_code, 200, complete.data)
        next_task = complete.data["next_task"]
        self.assertIsNotNone(next_task)
        self.assertEqual(next_task["repeat_weekdays"], [1, 3, 5])
        self.assertEqual(next_task["repeat_unit"], "week")
        self.assertEqual(next_task["series_id"], series_id)
        self.assertEqual(next_task["parent_task"], task_id)
        next_due = datetime.fromisoformat(next_task["due_at"].replace("Z", "+00:00"))
        self.assertEqual(next_due.date().isoformat(), "2026-09-07")
        self.assertEqual(next_due.isoweekday(), 1)

    def test_grouped_and_calendar_include_weekdays(self):
        """grouped + calendar payloads always include repeat_weekdays."""
        due = timezone.make_aware(datetime(2026, 9, 7, 15, 0, 0))
        created = self.client.post(
            "/api/v1/tasks/",
            {
                "title": "Календарные будни",
                "due_at": due.isoformat(),
                "repeat_unit": "week",
                "repeat_interval": 1,
                "repeat_weekdays": [1, 2, 3, 4, 5],
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        task_id = created.data["id"]

        grouped = self.client.get("/api/v1/tasks/grouped/")
        self.assertEqual(grouped.status_code, 200, grouped.data)
        found = None
        for group in grouped.data:
            for item in group.get("tasks") or []:
                if item["id"] == task_id:
                    found = item
                    break
        self.assertIsNotNone(found)
        self.assertEqual(found["repeat_weekdays"], [1, 2, 3, 4, 5])

        from apps.billing.models import Subscription
        from apps.billing.services import get_or_create_subscription

        sub = get_or_create_subscription(self.user)
        sub.status = Subscription.Status.ACTIVE
        sub.premium_until = None
        sub.save(update_fields=["status", "premium_until", "updated_at"])

        calendar = self.client.get("/api/v1/calendar/", {"view": "week", "date": "2026-09-07"})
        self.assertEqual(calendar.status_code, 200, calendar.data)
        cal_rows = calendar.data.get("tasks") or []
        cal_match = next((item for item in cal_rows if item["id"] == task_id), None)
        self.assertIsNotNone(cal_match)
        self.assertEqual(cal_match["repeat_weekdays"], [1, 2, 3, 4, 5])
