# Otter — Notifications (REST + WebSocket)

> **Kim uchun:** Nuxt (Web) + Flutter (Mobile) — bir xil contract  
> **REST (asosiy):** `/api/v1/notifications/`  
> **REST (alias):** `/api/notifications/`  
> **WS:** `wss://admin.ottertime.ru/ws/notifications/<access_token>/`  
> yoki `wss://...?token=<access_token>`  
> **Auth:** Bearer JWT (REST) / JWT in path yoki query (WS)

---

## Retention

Har user uchun DB da **oxirgi 20** ta notification saqlanadi.  
21-chi yaratilganda eng eskisi hard-delete qilinadi.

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

`data` — har doim `Record<string, string>` (nested object bo‘lsa JSON string).

`type` misollar: `task_reminder`, `task_assigned`, `task_updated`, `task_completed`, `system`, `premium`.

---

## REST

| Method | URL | Izoh |
|---|---|---|
| `GET` | `/api/v1/notifications/` | List (`is_read`, `limit`≤20, `offset`) + `unread_count` |
| `GET` | `/api/v1/notifications/{id}/` | **Auto mark-read** agar unread |
| `GET` | `/api/v1/notifications/unread-count/` | `{ "unread_count": N }` |
| `POST` | `/api/v1/notifications/{id}/read/` | Idempotent mark-read |
| `POST` | `/api/v1/notifications/read-all/` | `{ "updated": N, "unread_count": 0 }` |
| `DELETE` | `/api/v1/notifications/{id}/` | `204` |

Boshqa userniki → **404**.

### List response

```json
{
  "count": 2,
  "next": null,
  "previous": null,
  "unread_count": 1,
  "results": [ /* NotificationItem[] */ ]
}
```

---

## WebSocket

### Connect

```text
wss://admin.ottertime.ru/ws/notifications/<ACCESS_JWT>/
```

yoki

```text
wss://admin.ottertime.ru/ws/notifications/?token=<ACCESS_JWT>
```

- Auth fail → close code **4401**
- Auth OK → group `user_{id}`; darhol:

```json
{ "event": "unread_count", "unread_count": 3 }
```

### Heartbeat

Client → `{ "event": "ping" }`  
Server → `{ "event": "pong" }`

### Server → Client events

**1) notification.created**

```json
{
  "event": "notification.created",
  "notification": { /* NotificationItem */ },
  "unread_count": 4
}
```

**2) notification.updated** (mark-read / GET-by-id auto-read)

```json
{
  "event": "notification.updated",
  "notification": { /* is_read: true */ },
  "unread_count": 3
}
```

**3) notification.deleted**

```json
{
  "event": "notification.deleted",
  "id": 15,
  "unread_count": 2
}
```

**4) notifications.read_all**

```json
{
  "event": "notifications.read_all",
  "unread_count": 0
}
```

**5) unread_count** (connect da / ixtiyoriy)

```json
{ "event": "unread_count", "unread_count": 0 }
```

Multi-tab: bir tabda `read-all` → boshqa tablar WS event oladi.

---

## Flutter misol (WS)

```dart
final uri = Uri.parse('wss://admin.ottertime.ru/ws/notifications/$accessToken/');
final channel = WebSocketChannel.connect(uri);

channel.stream.listen((raw) {
  final msg = jsonDecode(raw);
  switch (msg['event']) {
    case 'notification.created':
      // badge + list insert
      break;
    case 'notifications.read_all':
      // badge = 0
      break;
  }
});

// heartbeat
channel.sink.add(jsonEncode({'event': 'ping'}));
```

## Nuxt / browser

```ts
const ws = new WebSocket(`wss://admin.ottertime.ru/ws/notifications/${accessToken}/`)
ws.onmessage = (e) => {
  const msg = JSON.parse(e.data)
  if (msg.event === 'notification.created') {
    // update store + badge
  }
}
```

---

## Backend: yaratish (internal)

```python
from apps.planner.notification_service import NotificationService

NotificationService.create(
    user=user,
    type="system",
    title="Otter",
    body="Xush kelibsiz!",
    data={"deeplink": "otter://home"},
    task=None,  # yoki Task instance / id
)
```

Bu: DB insert → trim(20) → WS `notification.created`.  
Task reminderlar FCM + shu service orqali inboxga yoziladi.

---

## Checklist

- [ ] REST: `/api/v1/notifications/` (yoki alias `/api/notifications/`)
- [ ] Login dan keyin WS connect + JWT
- [ ] `notification.created` → badge/list
- [ ] GET by id → auto-read (unread kamayadi)
- [ ] `read-all` + multi-tab sync
- [ ] Ping/pong + reconnect
- [ ] Boshqa user 404
