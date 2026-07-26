# Otter — Recurring tasks (spawn-on-complete)

> **Kim uchun:** frontend  
> **Base:** `https://admin.ottertime.ru` · `/api/v1/`  
> **Auth:** `Authorization: Bearer <access_token>`

---

## Qoida

| Amal | Backend nima qiladi |
|---|---|
| **Create** | Faqat **1** task qatori. Kelajakdagi kunlar/haftalar oldindan yaratilmaydi. |
| **Complete** | Shu task `done` + agar recurring bo‘lsa **1** ta `next_task` yaratiladi. |
| **Delete** | `?scope=this` (default) yoki `?scope=series` |

Frontend **hech qachon** keyingi occurrence ni o‘zi `POST /tasks/` qilib yaratmasin — faqat `next_task` ni UI ga qo‘shsin.

---

## 1. Create

```http
POST /api/v1/tasks/
Content-Type: application/json
```

```json
{
  "title": "Sport",
  "due_at": "2026-07-26T07:00:00+05:00",
  "repeat_unit": "day",
  "repeat_interval": 1
}
```

`repeat_unit`: `none` | `day` | `week` | `month` | `year`

**Response `201`** — bitta task, `series_id` bor:

```json
{
  "id": 10,
  "title": "Sport",
  "due_at": "2026-07-26T07:00:00+05:00",
  "repeat_unit": "day",
  "repeat_interval": 1,
  "series_id": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
  "is_completed": false,
  "next_task": null
}
```

`series_id` — seriya bo‘yicha umumiy UUID (delete series uchun).

---

## 2. Complete

```http
POST /api/v1/tasks/{id}/complete/
```

Yoki:

```http
PATCH /api/v1/tasks/{id}/
{ "is_completed": true }
```

**Response `200`** — completed task maydonlari + nested `next_task`:

```json
{
  "id": 10,
  "title": "Sport",
  "is_completed": true,
  "completed_at": "2026-07-26T08:00:00+05:00",
  "series_id": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
  "due_at": "2026-07-26T07:00:00+05:00",
  "repeat_unit": "day",
  "repeat_interval": 1,
  "next_task": {
    "id": 11,
    "title": "Sport",
    "is_completed": false,
    "series_id": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
    "due_at": "2026-07-27T07:00:00+05:00",
    "repeat_unit": "day",
    "repeat_interval": 1,
    "priority": "medium",
    "reminder_at": null,
    "attachments": []
  }
}
```

### UI

```text
1. POST /complete/
2. Agar next_task != null → listga qo‘shish (id=11)
3. Eski task (id=10) → completed / olib tashlash
```

Qayta complete — xavfsiz (idempotent): yana bitta `next_task` yaratilmaydi, xuddi shu `next_task` qaytadi.

`repeat_unit = none` yoki `repeat_until` tugagan → `"next_task": null`.

---

## 3. Delete

```http
DELETE /api/v1/tasks/{id}/?scope=this
DELETE /api/v1/tasks/{id}/?scope=series
```

| scope | Natija |
|---|---|
| `this` | Faqat shu occurrence |
| `series` | Shu `series_id` dagi **barcha** tasklar |

Dialog: «Только это» → `this`, «Все повторы» → `series`.

---

## Checklist (frontend)

- [ ] Recurring create → faqat 1 qator kutish
- [ ] Complete → `next_task` o‘qish va UI ga qo‘shish
- [ ] Qo‘lda ikkinchi `POST /tasks/` qilmaslik
- [ ] Delete dialog: `this` / `series`
- [ ] `series_id` ni saqlash (ixtiyoriy, series delete uchun)
