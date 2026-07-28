"""Diagnose why task reminders / inbox notifications are not delivered."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.planner.models import FCMDevice, Task, UserNotification
from apps.planner.notifications import dispatch_due_task_reminders, send_task_reminder


class Command(BaseCommand):
    help = (
        "Reminder/notification nima uchun kelmayotganini tekshiradi. "
        "Ixtiyoriy: --task-id, --email, --dispatch (haqiqatan yuborish)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--task-id", type=int, default=None)
        parser.add_argument("--email", type=str, default=None)
        parser.add_argument(
            "--dispatch",
            action="store_true",
            help="Due reminderlarni haqiqatan yuboradi (inbox + FCM).",
        )
        parser.add_argument("--limit", type=int, default=500)

    def handle(self, *args, **options):
        now = timezone.now()
        self.stdout.write(self.style.NOTICE(f"now (UTC) = {now.isoformat()}"))
        self.stdout.write(self.style.NOTICE(f"now (local) = {timezone.localtime(now).isoformat()}"))
        self.stdout.write("")

        self._check_firebase()
        user = self._resolve_user(options.get("email"))
        task_id = options.get("task_id")

        if task_id:
            self._inspect_task(task_id, now)
        else:
            self._inspect_queue(user=user, limit=options["limit"], now=now)

        if user:
            self._inspect_user(user)
        elif task_id:
            task = Task.objects.filter(pk=task_id).select_related("user").first()
            if task:
                self._inspect_user(task.user)

        self.stdout.write("")
        self.stdout.write(self.style.WARNING("=== XULOSA / KEYINGI QADAM ==="))
        self.stdout.write(
            "1) Agar due > 0 va reminder_delivered_at=null bo‘lsa — cron ishlamayapti "
            "yoki dispatch ishga tushirilmagan."
        )
        self.stdout.write(
            "2) Hozir yuborish:  python manage.py diagnose_reminders --dispatch"
        )
        self.stdout.write(
            "3) Cron: * * * * *  python manage.py dispatch_task_reminders"
        )
        self.stdout.write(
            "4) FCM uchun userda active device bo‘lishi kerak (POST /api/v1/devices/)."
        )
        self.stdout.write(
            "5) In-app inbox: GET /api/v1/notifications/  (device bo‘lmasa ham yaratiladi)."
        )

        if options["dispatch"]:
            self.stdout.write("")
            self.stdout.write(self.style.NOTICE("=== DISPATCH ISHGA TUSHDI ==="))
            if task_id:
                task = Task.objects.filter(pk=task_id).first()
                if not task:
                    self.stderr.write(self.style.ERROR(f"Task #{task_id} topilmadi"))
                    return
                result = send_task_reminder(task)
                self.stdout.write(f"task={task_id} result={result}")
            else:
                stats = dispatch_due_task_reminders(
                    limit=options["limit"],
                    user=user,
                )
                self.stdout.write(f"stats={stats}")

            # Qayta ko‘rsatish — inbox yaratildimi?
            self.stdout.write("")
            self.stdout.write(self.style.NOTICE("=== DISPATCH DAN KEYIN ==="))
            if task_id:
                self._inspect_task(task_id, timezone.now())
            elif user:
                self._inspect_user(user)
            else:
                self._inspect_queue(user=None, limit=min(options["limit"], 20), now=timezone.now())

    def _check_firebase(self):
        self.stdout.write(self.style.WARNING("=== FIREBASE ==="))
        try:
            from apps.accounts.utils import get_firebase_app

            app = get_firebase_app()
            self.stdout.write(self.style.SUCCESS(f"OK Firebase app={app.name}"))
        except Exception as exc:
            self.stdout.write(self.style.ERROR(f"FAIL Firebase: {type(exc).__name__}: {exc}"))
            self.stdout.write(
                "  → FCM push ishlamaydi, lekin inbox (UserNotification) baribir yaratilishi mumkin."
            )
        self.stdout.write("")

    def _resolve_user(self, email: str | None):
        if not email:
            return None
        User = get_user_model()
        user = User.objects.filter(email__iexact=email.strip()).first()
        if not user:
            self.stderr.write(self.style.ERROR(f"User topilmadi: {email}"))
            return None
        self.stdout.write(self.style.SUCCESS(f"User: id={user.id} email={user.email}"))
        return user

    def _inspect_task(self, task_id: int, now):
        self.stdout.write(self.style.WARNING(f"=== TASK #{task_id} ==="))
        task = Task.objects.filter(pk=task_id).select_related("user").first()
        if not task:
            self.stdout.write(self.style.ERROR("Task topilmadi"))
            return

        self.stdout.write(f"title              = {task.title!r}")
        self.stdout.write(f"user               = {task.user_id} {getattr(task.user, 'email', '')}")
        self.stdout.write(f"is_completed       = {task.is_completed}")
        self.stdout.write(f"due_at             = {task.due_at}")
        self.stdout.write(f"reminder_at        = {task.reminder_at}")
        self.stdout.write(f"reminder_offset    = {task.reminder_offset_minutes}")
        self.stdout.write(f"reminder_delivered = {task.reminder_delivered_at}")

        reasons = []
        if task.is_completed:
            reasons.append("SKIP: task completed")
        if not task.reminder_at:
            reasons.append("SKIP: reminder_at is NULL (offset yuborilmagan yoki hisoblanmagan)")
        elif task.reminder_at > now:
            delta = task.reminder_at - now
            reasons.append(f"WAIT: reminder_at hali kelmagan (+{delta})")
        else:
            reasons.append("DUE: reminder_at <= now")
        if task.reminder_delivered_at:
            reasons.append("SKIP: already delivered (reminder_delivered_at set)")
        else:
            reasons.append("PENDING: reminder_delivered_at is NULL")

        inbox = UserNotification.objects.filter(
            user=task.user,
            task=task,
            type=UserNotification.Type.TASK_REMINDER,
        ).order_by("-created_at")
        self.stdout.write(f"inbox_count        = {inbox.count()}")
        for n in inbox[:5]:
            self.stdout.write(
                f"  inbox id={n.id} is_read={n.is_read} created={n.created_at}"
            )

        devices = FCMDevice.objects.filter(user=task.user, is_active=True)
        self.stdout.write(f"active_fcm_devices = {devices.count()}")
        for d in devices[:5]:
            self.stdout.write(
                f"  device id={d.id} platform={d.platform} name={d.name!r}"
            )

        self.stdout.write("")
        for r in reasons:
            style = self.style.ERROR if r.startswith("SKIP") else (
                self.style.WARNING if r.startswith("WAIT") else self.style.SUCCESS
            )
            self.stdout.write(style(r))
        self.stdout.write("")

    def _inspect_queue(self, *, user=None, limit: int, now):
        self.stdout.write(self.style.WARNING("=== DUE QUEUE (yuborilishi kerak) ==="))
        qs = Task.objects.filter(
            is_completed=False,
            reminder_at__isnull=False,
            reminder_at__lte=now,
            reminder_delivered_at__isnull=True,
        )
        if user is not None:
            qs = qs.filter(user=user)
        qs = qs.select_related("user").order_by("reminder_at")
        total = qs.count()
        self.stdout.write(f"due_pending_count = {total}")
        if total == 0:
            self.stdout.write(
                self.style.WARNING(
                    "Navbat bo‘sh. Sabab: reminder hali kelmagan, yoki allaqachon delivered, "
                    "yoki reminder_at NULL."
                )
            )
        for task in qs[:limit]:
            late = now - task.reminder_at
            self.stdout.write(
                f"  task={task.id} user={task.user_id} "
                f"reminder_at={task.reminder_at} late={late} title={task.title!r}"
            )
        self.stdout.write("")

        self.stdout.write(self.style.WARNING("=== FUTURE (hali vaqti kelmagan) ==="))
        future = Task.objects.filter(
            is_completed=False,
            reminder_at__isnull=False,
            reminder_at__gt=now,
            reminder_delivered_at__isnull=True,
        )
        if user is not None:
            future = future.filter(user=user)
        future = future.order_by("reminder_at")
        self.stdout.write(f"future_count = {future.count()}")
        for task in future[:limit]:
            wait = task.reminder_at - now
            self.stdout.write(
                f"  task={task.id} reminder_at={task.reminder_at} wait={wait} title={task.title!r}"
            )
        self.stdout.write("")

        self.stdout.write(self.style.WARNING("=== RECENTLY DELIVERED ==="))
        delivered = Task.objects.filter(reminder_delivered_at__isnull=False)
        if user is not None:
            delivered = delivered.filter(user=user)
        delivered = delivered.order_by("-reminder_delivered_at")
        for task in delivered[:limit]:
            self.stdout.write(
                f"  task={task.id} delivered_at={task.reminder_delivered_at} "
                f"reminder_at={task.reminder_at} title={task.title!r}"
            )
        self.stdout.write("")

    def _inspect_user(self, user):
        self.stdout.write(self.style.WARNING(f"=== USER #{user.id} ==="))
        devices = FCMDevice.objects.filter(user=user)
        active = devices.filter(is_active=True).count()
        self.stdout.write(f"fcm_devices total={devices.count()} active={active}")
        for d in devices[:10]:
            self.stdout.write(
                f"  id={d.id} active={d.is_active} platform={d.platform} "
                f"device_id={d.device_id!r} last_seen={d.last_seen_at}"
            )

        notifs = UserNotification.objects.filter(user=user).order_by("-created_at")
        unread = notifs.filter(is_read=False).count()
        self.stdout.write(f"notifications total={notifs.count()} unread={unread}")
        for n in notifs[:10]:
            self.stdout.write(
                f"  id={n.id} type={n.type} is_read={n.is_read} "
                f"task={n.task_id} created={n.created_at} title={n.title!r}"
            )
        self.stdout.write("")
