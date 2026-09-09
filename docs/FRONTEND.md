# Otter — гайд для Frontend / Desktop / Flutter

Сводка изменений backend, которые касаются **клиентов** (Web, Windows, Android).

---

## 1. Premium: статус и тарифы

### Статус подписки

`GET /api/v1/premium/subscription/`  
`GET /api/v1/mobile/premium/subscription/`

Важные поля:

| Поле | Смысл |
|------|--------|
| `is_premium` | Есть ли Premium сейчас |
| `provider` | `robokassa` \| `rustore` \| пусто |
| `promo_used` | Пробный период уже был |
| `trial_available` | Можно ли ещё нажать «Попробовать бесплатно» |
| `premium_until` / `promo_until` | До когда действует |
| `status` | `none` \| `trial` \| `active` \| `cancelled` \| `expired` \| … |

Также: `GET /api/v1/settings/` → `is_premium`, `bottom_tabs`.

**Цены тарифов:** месяц **150 ₽**, год **1500 ₽** (из API тарифов, не хардкодить старые 299/2490).

---

## 2. Пробный период — только один раз

`POST /api/v1/premium/trial/` (и mobile)

| Ситуация | Результат |
|----------|-----------|
| Trial ещё не брали | OK → 30 дней |
| Уже брали (даже истёк) | `400` — «Пробный период уже был использован.» |
| Уже есть Premium | `400` — «Подписка уже активна.» |

**UI модалки Premium:**

- `trial_available === true` → показывать «Попробовать бесплатно (30 дн.)»
- `trial_available === false` → только оплата, кнопку trial скрыть

---

## 3. Paywall: Календарь / Матрица / Помодоро (Web & Desktop)

### Как должно быть

При клике на **Календарь / Матрица / Помодоро**, если `is_premium === false`:

1. Открыть модалку **«Оттер Premium»** (тарифы, trial, оплата).
2. Раздел **не открывать**.
3. **«Закрыть»** — только закрыть модалку, **доступ не давать**.
4. Каждый повторный клик без Premium → модалка **снова** (не «один раз за сессию»).

### Backend уже режет API

Без Premium → `403`:

```json
{ "code": "PREMIUM_REQUIRED", "detail": "Доступно только с Premium." }
```

| API | Premium |
|-----|---------|
| `GET /api/v1/calendar/` | да |
| `GET /api/v1/matrix/` | да |
| `…/matrix/settings/` | да |
| `…/pomodoro/…` | да |
| `POST/PATCH /tasks/` с `matrix_block` | да |
| обычный `POST /tasks/` (title, дата…) | нет (free) |

Не рисовать календарь/матрицу из кэша `/tasks/`, игнорируя 403.

### Ключи премиум-функций (Admin / API)

`GET /api/v1/premium/features/`

| key | title |
|-----|--------|
| `calendar` | Календарь |
| `matrix` | Матрица Эйзенхауэра |
| `pomodoro` | Помодоро |

---

## 4. Напоминания задач

### Баг

Задача без времени + `reminder_offset_minutes: 0` («В момент срока») → раньше пуш приходил сразу.

### Backend сейчас

Если offset `0` и срок уже ≤ now → `reminder_at = null` (пуша нет).

### Сдвиг времени после уже сработавшего пуша

Если задача уже напомнила, потом `due_at` сдвинули (календарный drag, +2 мин и т.д.):

- backend заново считает `reminder_at` из `reminder_offset_minutes` (даже если клиент прислал старый `reminder_at`);
- сбрасывает `reminder_delivered_at` и FCM delivery → пуш в **новое** время должен прийти.

Клиенту достаточно PATCH `due_at` (offset можно не слать — берётся сохранённый).

### Что слать с клиента

| Уведомление | API |
|-------------|-----|
| **Без уведомления** | не слать `reminder_offset_minutes` и `reminder_at` |
| **В момент срока** | `reminder_offset_minutes: 0` + конкретное время в `due_at` |
| За N минут | `reminder_offset_minutes: N` |

### UI дефолты (клиент)

| Время срока | Дефолт уведомления |
|-------------|-------------------|
| не задано | **Без уведомления** |
| задано | **В момент срока** |

---

## 5. Файлы в задаче

Картинка → поле `image`.  
Excel/PDF и др. → `files` / `file` / `attachment`, либо тоже `image` (backend сохранит как attachment, задача не упадёт).

`POST /api/v1/tasks/{id}/attachments/` — по-прежнему ок.

---

## 6. Android RuStore (Flutter)

Robokassa (Web/Windows) не трогать. Android — in-app Pay SDK, **без checkout URL**.

### Flow

1. `GET /api/v1/mobile/premium/tariffs/` → `rustore_product_id` (`otter_month` / `otter_year`).
2. Pay SDK: покупка, `appUserId` = backend `user.id`.
3. После SDK:

```http
POST /api/v1/mobile/premium/rustore/verify/
Authorization: Bearer …

{
  "productId": "otter_month",
  "purchaseId": "<uuid>",
  "orderId": "optional",
  "packageName": "com.your.app"
}
```

4. Premium только из ответа backend / `GET …/subscription/` — **не** локально после SDK.

### Коды verify

| code | HTTP |
|------|------|
| `SUBSCRIPTION_CREATED` | 200 |
| `SUBSCRIPTION_RESTORED` | 200 |
| `ACTIVE_SUBSCRIPTION_EXISTS` | 409 |
| `INVALID_PRODUCT` / `PURCHASE_NOT_FOUND` / `VERIFICATION_FAILED` | 400/503 |

Также: `POST …/rustore/restore/`, `POST …/premium/cancel/`.

---

## 7. Чеклист приёмки (клиент)

- [ ] Без Premium: клик Календарь/Матрица/Помодоро → модалка Premium, раздел закрыт.
- [ ] «Закрыть» → доступа к разделам нет; повторный клик → модалка снова.
- [ ] `trial_available: false` → нет кнопки «30 дней бесплатно».
- [ ] Цены 150 / 1500 с API.
- [ ] Задача без времени + «Без уведомления» → пуша сразу нет.
- [ ] Android: verify после покупки, Premium с backend.
