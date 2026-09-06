# `repeat_weekdays` — custom weekly recurrence

ISO weekday: **1 = Пн … 7 = Вс**

---

## Muammo (oldin)

Web/Android «Настроить повторение» orqali kunlarni tanlar edi (masalan Пн–Пт = `[1,2,3,4,5]`), lekin qayta ochganda UI faqat «Каждую неделю» ko‘rsatardi.

Client `repeat_weekdays` yuborardi, API esa saqlamasdi yoki response’da qaytarmasdi. LocalStorage / SharedPreferences yamoq — noto‘g‘ri yechim.

---

## Kontrakt (hozir backend)

### 1) Create / Update — `POST` / `PATCH /api/v1/tasks/`

```json
{
  "repeat_unit": "week",
  "repeat_interval": 1,
  "repeat_weekdays": [1, 2, 3, 4, 5]
}
```

| Qoida | Xulq |
|---|---|
| Saqlash | `repeat_weekdays` DB’da saqlanadi |
| Bo‘sh / `null` | aniq kunlar yo‘q = oddiy weekly |
| Validatsiya | faqat `1..7`, unique, sorted |
| `repeat_unit != "week"` | `repeat_weekdays` ignore/clear (`[]`) |

Noto‘g‘ri qiymat (masalan `8`) → **400**.

---

### 2) Barcha task response’larda maydon har doim chiqadi

Bo‘lmasa `[]` (null emas).

- `GET /api/v1/tasks/{id}/`
- `GET /api/v1/tasks/` (list / search)
- `GET /api/v1/tasks/grouped/`
- `GET /api/v1/calendar/`
- `POST /api/v1/tasks/{id}/complete/` — asosiy task **va** `next_task`
- matrix / list — qayerda `ApiTask` bo‘lsa

Misol:

```json
{
  "id": 123,
  "repeat_unit": "week",
  "repeat_interval": 1,
  "repeat_weekdays": [1, 2, 3, 4, 5],
  "series_id": "...",
  "parent_task": null,
  "next_task": {
    "id": 456,
    "repeat_unit": "week",
    "repeat_interval": 1,
    "repeat_weekdays": [1, 2, 3, 4, 5],
    "series_id": "...",
    "parent_task": 123,
    "due_at": "..."
  }
}
```

Oddiy weekly (kunlar tanlanmagan):

```json
{
  "repeat_unit": "week",
  "repeat_interval": 1,
  "repeat_weekdays": []
}
```

---

### 3) Complete → `next_task`

Takrorlanuvchi task complete bo‘lganda:

- `next_task.repeat_weekdays` = otaniki (nusxa)
- `next_task.due_at` tanlangan weekday qoidasiga mos  
  masalan Пн/Ср/Пт, juma complete → keyingi **dushanba** (shu soat)

---

## Client UI qoidasi

```
repeat_unit === "week" && repeat_weekdays.length > 0
  → «Настроить повторение» + chips (tanlangan kunlar)

repeat_unit === "week" && repeat_weekdays.length === 0
  → oddiy «Каждую неделю»
```

Response’dan weekday’larni tashlab yuborish = bug. Local cache yamoq endi shart emas.

---

## Acceptance

1. Пн–Пт bilan create/update → GET’da `[1,2,3,4,5]`
2. App restart / boshqa client’da ham kunlar saqlanadi (local cache’siz)
3. Complete’dan keyin `next_task.repeat_weekdays` otaniki bilan bir xil
4. `tasks/grouped/` va `calendar` ham weekday’larni qaytaradi

---

Migratsiya: `0016_task_repeat_weekdays`. Deploy’da `migrate` kerak.
