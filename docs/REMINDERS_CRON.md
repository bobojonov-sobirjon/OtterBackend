# Otter — Task reminders cron (production)

Reminder `reminder_offset_minutes` / `reminder_at` faqat **vaqt kelganda** inbox + FCM ga yuboriladi.

## Nima uchun notification kelmasligi mumkin

Taskda `reminder_at` to‘g‘ri bo‘lsa ham (`due − 5 min`), avtomatik yuborish uchun serverda scheduler kerak edi.

```bash
cd /var/www/OtterBackend
source venv/bin/activate   # agar venv bo‘lsa
python manage.py dispatch_task_reminders
```

Natija misol: `tasks=1 sent=0 failed=0 skipped=0 inbox=1`

## Cron (har daqiqa) — majburiy (app yopiq paytda FCM uchun)

```cron
* * * * * cd /var/www/OtterBackend && /var/www/OtterBackend/venv/bin/python manage.py dispatch_task_reminders >> /var/log/otter-reminders.log 2>&1
```

Yoki systemd timer:

```ini
# /etc/systemd/system/otter-reminders.service
[Unit]
Description=Otter dispatch task reminders

[Service]
Type=oneshot
User=www-data
WorkingDirectory=/var/www/OtterBackend
ExecStart=/var/www/OtterBackend/venv/bin/python manage.py dispatch_task_reminders
```

```ini
# /etc/systemd/system/otter-reminders.timer
[Unit]
Description=Run Otter reminders every minute

[Timer]
OnBootSec=30s
OnUnitActiveSec=60s
AccuracySec=10s

[Install]
WantedBy=timers.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now otter-reminders.timer
```

## App ochilganda (kod)

Endi quyidagilar ham due reminderlarni flush qiladi (cron kechiksa ham):

- `GET /api/v1/notifications/`
- `GET /api/v1/notifications/unread-count/`
- `GET /api/v1/reminders/due/`
- WS `/ws/notifications/` connect

Shu bilan inboxga yozuv tushadi + WS `notification.created`.  
**App yopiq** paytda push uchun baribir **cron** kerak.

## Task #110 misol

```json
"reminder_at": "2026-07-27T21:35:00+05:00",
"reminder_offset_minutes": 5,
"reminder_delivered_at": null
```

`reminder_at` to‘g‘ri. Agar `reminder_delivered_at` hali `null` va vaqt o‘tgan bo‘lsa — dispatch ishlamagan. Serverda commandni bir marta ishga tushiring.
