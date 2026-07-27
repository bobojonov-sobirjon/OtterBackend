# Otter — Notifications (REST + WebSocket)

> **Kim uchun:** Nuxt (Web) + Flutter (Mobile) — bir xil contract  
> **REST (asosiy):** `/api/v1/notifications/`  
> **REST (alias):** `/api/notifications/`  
> **WS (tavsiya):** `wss://admin.ottertime.ru/ws/notifications/?token=<access_token>`  
> **Auth:** Bearer JWT (REST) / JWT query yoki path (WS)

---

## Muhim: Web ulanish ishlamayotganda

Brauzer `Origin: https://ottertime.ru` yuboradi, API esa `admin.ottertime.ru`.  
Backend endi `ottertime.ru` ni WS Origin allowlistga qo‘shadi — **deploy qilish shart**.

### Frontend (Nodirbek) — query token

```ts
const ws = new WebSocket(
  `wss://admin.ottertime.ru/ws/notifications/?token=${encodeURIComponent(accessToken)}`,
)
ws.onopen = () => console.log('WS ok')
ws.onclose = (e) => console.log('WS close', e.code) // 4401 = auth
ws.onerror = (e) => console.error('WS error', e)
```

### Backend / DevOps checklist

1. Yangi kodni **deploy** qiling (WS consumer + Origin allowlist).
2. Process **Daphne/ASGI** bo‘lsin (`gunicorn` WSGI WebSocket bermaydi):

```bash
daphne -b 127.0.0.1 -p 8000 config.asgi:application
```

3. Nginx `/ws/` uchun Upgrade:

```nginx
location /ws/ {
    proxy_pass http://127.0.0.1:8000;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_read_timeout 86400;
}
```

4. `.env`:

```env
CORS_ORIGINS=https://ottertime.ru,https://www.ottertime.ru,https://admin.ottertime.ru,http://localhost:3000
```

---

## Retention

Har user uchun DB da **oxirgi 20** ta notification.  
21-chi → eng eskisi o‘chiriladi.

---

## NotificationItem

```json
{
  "id": 15,
  "type": "task_reminder",
  "title": "Напоминание о задаче",
  "body": "Hisobot",
  "data": {
    "type": "task_reminder",
    "task_id": "123",
    "notification_id": "15",
    "deeplink": "otter://tasks/123"
  },
  "task": 123,
  "is_read": false,
  "read_at": null,
  "created_at": "2026-07-27T12:00:00+05:00"
}
```

`data` = `Record<string, string>`.

---

## REST

| Method | URL | Izoh |
|---|---|---|
| `GET` | `/api/v1/notifications/` | List + `unread_count` (`limit` max 20) |
| `GET` | `/api/v1/notifications/{id}/` | Auto mark-read |
| `GET` | `/api/v1/notifications/unread-count/` | `{ "unread_count": N }` |
| `POST` | `/api/v1/notifications/{id}/read/` | Idempotent |
| `POST` | `/api/v1/notifications/read-all/` | `{ "updated", "unread_count": 0 }` |
| `DELETE` | `/api/v1/notifications/{id}/` | `204` |

Boshqa user → **404**.

---

## WebSocket events

Connect dan keyin:

```json
{ "event": "unread_count", "unread_count": 3 }
```

| event | Payload |
|---|---|
| `notification.created` | `{ notification, unread_count }` |
| `notification.updated` | `{ notification, unread_count }` |
| `notification.deleted` | `{ id, unread_count }` |
| `notifications.read_all` | `{ unread_count: 0 }` |
| `pong` | ping javobi |

Client ping: `{ "event": "ping" }`.

---

## Checklist

- [ ] Deploy + Daphne + nginx `/ws/` Upgrade
- [ ] `CORS_ORIGINS` da `https://ottertime.ru`
- [ ] Nuxt: `?token=` + `onclose` code log
- [ ] Logout da WS close, login da reconnect
