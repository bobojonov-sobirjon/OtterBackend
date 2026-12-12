"""Planner business logic: recurrence, calendar, matrix filters, groups, reminders."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import calendar

from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from .models import AppSettings, MatrixBlockSetting, NotificationDelivery, Task


def _add_months(value, months: int):
    """Shift datetime by N months without python-dateutil."""
    month = value.month - 1 + months
    year = value.year + month // 12
    month = month % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def resolve_user_timezone(user) -> ZoneInfo:
    """IANA timezone from AppSettings, fallback to Django default."""
    tz_name = "Europe/Moscow"
    try:
        settings_obj = AppSettings.objects.filter(user=user).only("timezone").first()
        if settings_obj and settings_obj.timezone:
            tz_name = settings_obj.timezone
    except Exception:
        pass
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        return ZoneInfo("Europe/Moscow")


def activate_user_timezone(user):
    """Activate user timezone for the current request/thread."""
    timezone.activate(resolve_user_timezone(user))


def local_now(user=None):
    if user is not None:
        return timezone.now().astimezone(resolve_user_timezone(user))
    return timezone.localtime()


def task_group_key(task: Task, *, now=None) -> str:
    """Which system list the task belongs to (for search → open in correct list)."""
    if now is None:
        now = timezone.localtime()
    if task.is_completed:
        return "completed"
    if not task.due_at and not task.start_at:
        return "no_deadline"
    anchor = task.due_at or task.start_at
    due_local = timezone.localtime(anchor)
    today = now.date()
    tomorrow = today + timedelta(days=1)
    due_date = due_local.date()
    if not task.is_all_day and anchor < now:
        return "overdue"
    if task.is_all_day and due_date < today:
        return "overdue"
    if due_date == today:
        return "today"
    if due_date == tomorrow:
        return "tomorrow"
    return "later"


def shift_dt(value, unit: str, interval: int):
    if value is None:
        return None
    interval = max(int(interval or 1), 1)
    if unit == Task.RepeatUnit.DAY:
        return value + timedelta(days=interval)
    if unit == Task.RepeatUnit.WEEK:
        return value + timedelta(weeks=interval)
    if unit == Task.RepeatUnit.MONTH:
        return _add_months(value, interval)
    if unit == Task.RepeatUnit.YEAR:
        return _add_months(value, interval * 12)
    return value


def normalize_repeat_weekdays(raw) -> list[int]:
    """ISO weekdays 1=Mon … 7=Sun, unique, sorted. Empty = plain weekly."""
    if raw in (None, "", []):
        return []
    if not isinstance(raw, (list, tuple)):
        raise ValueError("repeat_weekdays должен быть списком чисел 1–7.")
    seen: set[int] = set()
    days: list[int] = []
    for item in raw:
        try:
            day = int(item)
        except (TypeError, ValueError) as exc:
            raise ValueError("repeat_weekdays: допустимы только целые 1–7.") from exc
        if day < 1 or day > 7:
            raise ValueError("repeat_weekdays: допустимы только числа 1–7 (ISO).")
        if day not in seen:
            seen.add(day)
            days.append(day)
    days.sort()
    return days


def next_weekday_occurrence(value, weekdays: list[int], interval: int = 1):
    """Next datetime after `value` matching ISO weekdays. Same clock time."""
    if value is None or not weekdays:
        return None
    interval = max(int(interval or 1), 1)
    current = value.isoweekday()
    later = [day for day in weekdays if day > current]
    if later:
        return value + timedelta(days=later[0] - current)
    first = weekdays[0]
    days = (7 - current) + first + 7 * (interval - 1)
    return value + timedelta(days=days)


def ensure_series_id(task: Task) -> uuid.UUID:
    if task.series_id:
        return task.series_id
    task.series_id = uuid.uuid4()
    task.save(update_fields=["series_id", "updated_at"])
    return task.series_id


def cancel_future_occurrences(task: Task) -> int:
    """
    When the user turns off repeat, remove incomplete spawned follow-ups
    so the series does not keep reappearing after complete.
    """
    deleted = 0
    children = list(
        task.child_occurrences.filter(is_completed=False).values_list("id", flat=True)
    )
    if children:
        count, _ = Task.objects.filter(id__in=children).delete()
        deleted += count

    if task.series_id:
        qs = Task.objects.filter(
            user=task.user,
            series_id=task.series_id,
            is_completed=False,
        ).exclude(pk=task.pk)
        anchor = task.due_at or task.start_at
        if anchor is not None:
            later = qs.filter(Q(due_at__gt=anchor) | Q(start_at__gt=anchor))
            count, _ = later.delete()
            deleted += count
    return deleted


def _existing_next_occurrence(task: Task) -> Task | None:
    """Idempotent lookup: child spawned from this task, or next open in series."""
    child = (
        task.child_occurrences.filter(is_completed=False)
        .order_by("created_at", "id")
        .first()
    )
    if child:
        return child
    if not task.series_id:
        return None
    qs = Task.objects.filter(
        user=task.user,
        series_id=task.series_id,
        is_completed=False,
    ).exclude(pk=task.pk)
    if task.due_at is not None:
        later = qs.filter(due_at__gt=task.due_at).order_by("due_at", "id").first()
        if later:
            return later
    return qs.filter(parent_task=task).order_by("created_at", "id").first()


def _next_schedule(task: Task) -> tuple:
    """
    Compute next occurrence datetimes from this instance.
    Prefer due_at as recurrence anchor; also shift start/end/reminder.
    Custom weekly days (repeat_weekdays) pick the next matching weekday.
    """
    unit = task.repeat_unit
    interval = task.repeat_interval or 1
    weekdays = normalize_repeat_weekdays(getattr(task, "repeat_weekdays", None))

    if unit == Task.RepeatUnit.WEEK and weekdays:
        anchor = task.due_at or task.start_at
        if anchor is None:
            anchor = timezone.now()
        next_anchor = next_weekday_occurrence(anchor, weekdays, interval)
        delta = next_anchor - anchor
        next_due = (task.due_at + delta) if task.due_at else None
        next_start = (task.start_at + delta) if task.start_at else None
        next_end = (task.end_at + delta) if task.end_at else None
        next_reminder = (task.reminder_at + delta) if task.reminder_at else None
        if next_due is None and next_start is None:
            next_due = next_anchor
            if task.reminder_offset_minutes is not None:
                next_reminder = next_due - timedelta(minutes=task.reminder_offset_minutes)
        return next_due, next_start, next_end, next_reminder

    next_due = shift_dt(task.due_at, unit, interval)
    next_start = shift_dt(task.start_at, unit, interval)
    next_end = shift_dt(task.end_at, unit, interval)
    next_reminder = shift_dt(task.reminder_at, unit, interval)

    # If task had no due_at but had start_at, keep due empty unless client used due.
    # If neither date exists, anchor due_at from "now" so the series can continue.
    if next_due is None and next_start is None and task.due_at is None and task.start_at is None:
        next_due = shift_dt(timezone.now(), unit, interval)
        if task.reminder_offset_minutes is not None:
            next_reminder = next_due - timedelta(minutes=task.reminder_offset_minutes)
    return next_due, next_start, next_end, next_reminder


def _copy_task_files(source: Task, target: Task) -> None:
    """Copy image + attachments onto the next occurrence (separate file rows)."""
    from django.core.files.base import ContentFile

    from .models import TaskAttachment

    if source.image:
        source.image.open("rb")
        try:
            raw = source.image.read()
        finally:
            source.image.close()
        name = source.image.name.rsplit("/", 1)[-1]
        target.image.save(name, ContentFile(raw), save=True)

    for att in source.attachments.all():
        if not att.file:
            continue
        att.file.open("rb")
        try:
            raw = att.file.read()
        finally:
            att.file.close()
        filename = att.original_name or att.file.name.rsplit("/", 1)[-1]
        TaskAttachment.objects.create(
            task=target,
            file=ContentFile(raw, name=filename),
            original_name=att.original_name or filename,
            content_type=att.content_type,
            size=att.size or len(raw),
        )


@transaction.atomic
def complete_task_with_repeat(task: Task) -> tuple[Task, Task | None]:
    """
    Spawn-on-complete:
    - mark this task done
    - if recurring, create exactly ONE next occurrence (same series_id)
    - idempotent: re-complete returns the same next_task
    Returns (completed_task, next_task_or_none).
    """
    task = Task.objects.select_for_update().get(pk=task.pk)

    if task.is_completed:
        return task, _existing_next_occurrence(task)

    task.mark_completed(True)
    task.save(update_fields=["is_completed", "completed_at", "updated_at"])

    if task.repeat_unit == Task.RepeatUnit.NONE:
        return task, None

    series_id = ensure_series_id(task)

    existing = _existing_next_occurrence(task)
    if existing:
        return task, existing

    next_due, next_start, next_end, next_reminder = _next_schedule(task)

    if task.repeat_until:
        anchor = next_due or next_start
        if anchor and timezone.localtime(anchor).date() > task.repeat_until:
            return task, None

    next_task = Task.objects.create(
        user=task.user,
        title=task.title,
        description=task.description,
        due_at=next_due,
        start_at=next_start,
        end_at=next_end,
        reminder_at=next_reminder,
        reminder_offset_minutes=task.reminder_offset_minutes,
        reminder_delivered_at=None,
        repeat_unit=task.repeat_unit,
        repeat_interval=task.repeat_interval,
        repeat_until=task.repeat_until,
        repeat_weekdays=normalize_repeat_weekdays(getattr(task, "repeat_weekdays", None)),
        series_id=series_id,
        parent_task=task,
        priority=task.priority,
        matrix_block=task.matrix_block,
        is_all_day=task.is_all_day,
        is_completed=False,
    )
    _copy_task_files(task, next_task)
    next_task.refresh_from_db()
    return task, next_task


@transaction.atomic
def delete_task(task: Task, *, scope: str = "this") -> dict:
    """
    scope=this — delete only this occurrence.
    scope=series — delete this and all other tasks in the series.
    """
    scope = (scope or "this").lower()
    if scope == "series" and task.series_id:
        deleted, _ = Task.objects.filter(user=task.user, series_id=task.series_id).delete()
        return {"deleted": deleted, "scope": "series"}
    task_id = task.id
    task.delete()
    return {"deleted": 1, "scope": "this", "id": task_id}


def apply_matrix_filters(queryset: QuerySet, setting, *, now=None) -> QuerySet:
    """Применяет комбинацию priority AND (любой из date_filters)."""
    if now is None:
        now = timezone.localtime()

    priorities = setting.allowed_priorities or []
    if isinstance(priorities, list) and priorities:
        queryset = queryset.filter(priority__in=priorities)

    date_filters = list(getattr(setting, "date_filters", None) or [])
    legacy_filter = (setting.date_filter or "").strip().lower()
    if not date_filters and legacy_filter:
        date_filters = [legacy_filter]
    date_filters = [str(item).strip().lower() for item in date_filters if str(item).strip()]
    if not date_filters or any(item in {"any", "all"} for item in date_filters):
        return queryset

    today = now.date()
    tomorrow = today + timedelta(days=1)
    start_today = timezone.make_aware(datetime.combine(today, datetime.min.time()))
    start_tomorrow = timezone.make_aware(datetime.combine(tomorrow, datetime.min.time()))
    start_day_after = timezone.make_aware(
        datetime.combine(tomorrow + timedelta(days=1), datetime.min.time())
    )

    conditions = Q()
    for date_filter in date_filters:
        if date_filter == "overdue":
            conditions |= (
                Q(is_all_day=False, due_at__lt=now)
                | Q(is_all_day=False, due_at__isnull=True, start_at__lt=now)
                | Q(is_all_day=True, due_at__date__lt=today)
                | Q(is_all_day=True, due_at__isnull=True, start_at__date__lt=today)
            )
        elif date_filter == "today":
            conditions |= (
                Q(due_at__gte=start_today, due_at__lt=start_tomorrow)
                | Q(start_at__gte=start_today, start_at__lt=start_tomorrow)
            )
        elif date_filter == "tomorrow":
            conditions |= (
                Q(due_at__gte=start_tomorrow, due_at__lt=start_day_after)
                | Q(start_at__gte=start_tomorrow, start_at__lt=start_day_after)
            )
        elif date_filter == "later":
            conditions |= Q(due_at__gte=start_day_after) | Q(start_at__gte=start_day_after)
        elif date_filter in {"no_deadline", "no_date"}:
            conditions |= Q(due_at__isnull=True, start_at__isnull=True)
        elif date_filter in {"with_deadline", "with_date"}:
            conditions |= (
                Q(due_at__isnull=False) | Q(start_at__isnull=False)
            )

    if not conditions:
        return queryset
    return queryset.filter(conditions).distinct()


def matrix_block_for_task(task: Task, settings_items=None, *, now=None) -> str:
    """Определяет блок задачи по первой настроенной комбинации дата+приоритет."""
    if settings_items is None:
        settings_items = MatrixBlockSetting.objects.filter(user=task.user).order_by("id")
    if now is None:
        now = timezone.localtime()

    for setting in settings_items:
        priorities = setting.allowed_priorities or []
        date_filters = list(getattr(setting, "date_filters", None) or [])
        date_filter = (setting.date_filter or "").strip().lower()
        # Empty default rule must not capture every task.
        if not priorities and not date_filters and date_filter in {"", "any", "all"}:
            continue
        candidate = apply_matrix_filters(
            Task.objects.filter(pk=task.pk),
            setting,
            now=now,
        )
        if candidate.exists():
            return setting.block
    return task.matrix_block


@transaction.atomic
def reassign_matrix_tasks(user) -> int:
    """Перераспределяет активные задачи по пользовательским правилам матрицы."""
    settings_items = list(MatrixBlockSetting.objects.filter(user=user).order_by("id"))
    if not settings_items:
        return 0
    now = timezone.localtime()
    changed = 0
    for task in Task.objects.filter(user=user, is_completed=False):
        block = matrix_block_for_task(task, settings_items, now=now)
        if block != task.matrix_block:
            Task.objects.filter(pk=task.pk).update(matrix_block=block, updated_at=timezone.now())
            changed += 1
    return changed


def calendar_task_queryset(user, start_dt, end_dt) -> QuerySet:
    """
    Tasks for calendar range.
    - Timed / all-day with date in range (via start_at, due_at, or overlapping end_at)
    - Does NOT include undated tasks (both dates null) — backlog C10/C52
    """
    in_start = Q(start_at__gte=start_dt, start_at__lt=end_dt)
    in_due = Q(due_at__gte=start_dt, due_at__lt=end_dt)
    overlaps = Q(start_at__lt=end_dt, end_at__gt=start_dt)
    return (
        Task.objects.filter(user=user)
        .filter(in_start | in_due | overlaps)
        .exclude(start_at__isnull=True, due_at__isnull=True)
        .distinct()
        .order_by("start_at", "due_at", "id")
    )


def split_calendar_tasks(tasks) -> tuple[list[Task], list[Task]]:
    """Split into all-day (date only) vs timed."""
    all_day = []
    timed = []
    for task in tasks:
        if task.is_all_day:
            all_day.append(task)
        else:
            timed.append(task)
    return all_day, timed


def pending_reminders_queryset(user, *, until=None) -> QuerySet:
    """Reminders that should fire (for mobile/web local or push polling)."""
    if until is None:
        until = timezone.now()
    return Task.objects.filter(
        user=user,
        is_completed=False,
        reminder_at__isnull=False,
        reminder_at__lte=until,
        reminder_delivered_at__isnull=True,
    ).order_by("reminder_at")


def ack_reminder(task: Task) -> Task:
    """Подтверждает, что уведомление показано пользователю."""
    task.reminder_delivered_at = timezone.now()
    task.save(update_fields=["reminder_delivered_at", "updated_at"])
    return task


@transaction.atomic
def snooze_reminder(task: Task, minutes: int) -> Task:
    """Откладывает reminder и очищает старые delivery-записи для повторной отправки."""
    minutes = max(1, min(int(minutes), 24 * 60))
    task.reminder_at = timezone.now() + timedelta(minutes=minutes)
    task.reminder_delivered_at = None
    task.save(
        update_fields=[
            "reminder_at",
            "reminder_delivered_at",
            "updated_at",
        ]
    )
    NotificationDelivery.objects.filter(task=task).delete()
    return task
