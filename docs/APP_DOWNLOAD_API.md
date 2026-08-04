# Otter — Application Download APIs

> **Kim uchun:** Windows desktop + Mobile (Flutter) + Web  
> **Base URL:** `https://admin.ottertime.ru`  
> **Auth:** kerak emas (public `AllowAny`)  
> **Manba:** barcha URL/version Admin paneldan boshqariladi — clientda hardcode qilmang

---

## Admin Panel

**Yo‘l:** Admin → **«0. Настройки приложения (дистрибутив)»**  
(Model: `ApplicationSettings`, singleton — bitta yozuv)

| Maydon | Ma’nosi |
|---|---|
| Windows version | Masalan `1.2.0` |
| Windows установщик (.exe) | Upload / replace `OtterSetup.exe` |
| Принудительное обновление | `force_update` |
| RuStore | Mobil do‘kon linki |
| Google Play | Ixtiyoriy (bo‘sh → API da `null`) |
| App Store | Ixtiyoriy (bo‘sh → API da `null`) |

Saqlagach API **darhol** yangi qiymatlarni qaytaradi. Faqat oxirgi yuklangan `.exe` beriladi.

---

## API 1 — Windows download

```http
GET /api/app/windows
```

### Response

```json
{
  "version": "1.2.0",
  "download_url": "https://admin.ottertime.ru/media/app_releases/windows/OtterSetup.exe",
  "force_update": false
}
```

| Field | Type | Izoh |
|---|---|---|
| `version` | string | Admin’dagi Windows versiya |
| `download_url` | string \| null | Yuklangan `.exe` ning absolute URL i; fayl yo‘q bo‘lsa `null` |
| `force_update` | boolean | Majburiy yangilash |

### Curl

```bash
curl https://admin.ottertime.ru/api/app/windows
```

### Windows client (tavsiya)

1. App start / check-update da `GET /api/app/windows` chaqiring.
2. Local `version` ni `response.version` bilan solishtiring.
3. Yangi versiya bo‘lsa (yoki `force_update === true`) — `download_url` dan installer yuklab oling.
4. `download_url === null` bo‘lsa — update UI ni yashiring / xabar bering.

```ts
type WindowsDownload = {
  version: string
  download_url: string | null
  force_update: boolean
}

const res = await fetch('https://admin.ottertime.ru/api/app/windows')
const data: WindowsDownload = await res.json()
```

---

## API 2 — Mobile store links

```http
GET /api/app/mobile
```

### Response

```json
{
  "rustore": "https://www.rustore.ru/catalog/app/com.otter.app",
  "google_play": null,
  "app_store": null
}
```

| Field | Type | Izoh |
|---|---|---|
| `rustore` | string \| null | RuStore |
| `google_play` | string \| null | Hozircha ixtiyoriy |
| `app_store` | string \| null | Hozircha ixtiyoriy |

Bo‘sh Admin maydon → `null` (bo‘sh string emas).

### Curl

```bash
curl https://admin.ottertime.ru/api/app/mobile
```

### Flutter / Mobile (tavsiya)

```dart
final res = await http.get(Uri.parse('https://admin.ottertime.ru/api/app/mobile'));
final data = jsonDecode(res.body) as Map<String, dynamic>;

final rustore = data['rustore'] as String?;
final googlePlay = data['google_play'] as String?;
final appStore = data['app_store'] as String?;
```

Store URL larni app ichida hardcode qilmang — doim shu APIdan oling.

---

## Qoidalar

1. **Hardcode yo‘q** — Windows `download_url` va store linklari faqat shu endpointlardan.
2. **Latest only** — Admin’da bitta joriy `.exe`; eski fayl almashtiriladi.
3. **Immediate** — Admin Save → keyingi GET yangi ma’lumot.
4. **Public** — JWT / session shart emas.
5. Trailing slash ixtiyoriy: `/api/app/windows` va `/api/app/windows/` ikkalasi ham ishlaydi.

---

## Tekshirish checklist

- [ ] Admin’da `.exe` yuklash → `GET /api/app/windows` da `download_url` to‘ldirilgan
- [ ] Version / `force_update` o‘zgartirish → API darhol aks ettiradi
- [ ] RuStore link → `GET /api/app/mobile` da `rustore`
- [ ] Google Play / App Store bo‘sh → `null`
- [ ] Auth headersiz 200 OK
