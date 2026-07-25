# Otter — Task Attachments (multiple file upload)

> **Kim uchun:** Flutter / React Native / Web frontend  
> **Base URL:** `https://admin.ottertime.ru`  
> **Auth:** `Authorization: Bearer <access_token>`

---

## Muhim

Fayl yuklash **JSON emas** — faqat **`multipart/form-data`**.

| Noto‘g‘ri | To‘g‘ri |
|---|---|
| `Content-Type: application/json` | `Content-Type: multipart/form-data` |
| Body: `{ "files": "..." }` | Form-data: File field(lar) |

---

## Endpointlar

| Method | URL | Vazifa |
|---|---|---|
| `GET` | `/api/v1/tasks/{task_id}/attachments/` | Fayllar ro‘yxati |
| `POST` | `/api/v1/tasks/{task_id}/attachments/` | 1 yoki ko‘p fayl yuklash |
| `DELETE` | `/api/v1/tasks/{task_id}/attachments/{attachment_id}/` | Bitta faylni o‘chirish |

Task detail / list javobida ham `attachments` array bor.

---

## Upload (POST) — form-data

```http
POST /api/v1/tasks/{task_id}/attachments/
Authorization: Bearer <access_token>
Content-Type: multipart/form-data
```

### Form fieldlar

| Key | Type | Majburiy | Izoh |
|---|---|---|---|
| `files` | File (bir necha marta) | tavsiya | Multiple upload uchun shu nom |
| `file` | File | ixtiyoriy | Single yoki multiple |
| `attachment` | File | ixtiyoriy | Alias |

**Qoida:** bir xil key (`files`) ni bir necha marta yuborasiz — har biri alohida fayl.

### Postman

1. Method: `POST`
2. URL: `/api/v1/tasks/123/attachments/`
3. Header: `Authorization: Bearer ...`
4. Body → **form-data**
5. Key = `files`, Type = **File** → 1-fayl
6. Yana qator: Key = `files`, Type = **File** → 2-fayl
7. Kerakcha takrorlang

Bitta fayl uchun ham shu — faqat bitta `files` (yoki `file`) qatori.

### Response `201`

```json
{
  "count": 2,
  "attachments": [
    {
      "id": 5,
      "file_url": "https://admin.ottertime.ru/media/task_attachments/a.pdf",
      "original_name": "a.pdf",
      "content_type": "application/pdf",
      "size": 12345,
      "created_at": "2026-07-25T08:00:00+05:00"
    },
    {
      "id": 6,
      "file_url": "https://admin.ottertime.ru/media/task_attachments/b.png",
      "original_name": "b.png",
      "content_type": "image/png",
      "size": 6789,
      "created_at": "2026-07-25T08:00:00+05:00"
    }
  ]
}
```

Bitta fayl yuborsangiz ham format shu: `count: 1`, `attachments: [ {...} ]`.

### Xato `400`

```json
{
  "file": [
    "Нужен хотя бы один файл (multipart fields: files / file / attachment)."
  ]
}
```

---

## List (GET)

```http
GET /api/v1/tasks/{task_id}/attachments/
Authorization: Bearer <access_token>
```

**Response `200`** — array:

```json
[
  {
    "id": 5,
    "file_url": "https://admin.ottertime.ru/media/task_attachments/a.pdf",
    "original_name": "a.pdf",
    "content_type": "application/pdf",
    "size": 12345,
    "created_at": "..."
  }
]
```

---

## Delete

```http
DELETE /api/v1/tasks/{task_id}/attachments/{attachment_id}/
Authorization: Bearer <access_token>
```

**Response:** `204 No Content`

---

## Flutter (`http` package)

```dart
import 'package:http/http.dart' as http;

Future<void> uploadTaskFiles({
  required String baseUrl,
  required String token,
  required int taskId,
  required List<String> filePaths,
}) async {
  final req = http.MultipartRequest(
    'POST',
    Uri.parse('$baseUrl/api/v1/tasks/$taskId/attachments/'),
  );
  req.headers['Authorization'] = 'Bearer $token';

  for (final path in filePaths) {
    req.files.add(await http.MultipartFile.fromPath('files', path));
  }

  final streamed = await req.send();
  final body = await streamed.stream.bytesToString();
  // streamed.statusCode == 201 → success
  // body: { "count": N, "attachments": [...] }
}
```

---

## Flutter (Dio)

```dart
import 'package:dio/dio.dart';

Future<Response> uploadTaskFilesDio({
  required Dio dio,
  required int taskId,
  required List<String> filePaths,
}) async {
  final form = FormData();

  for (final path in filePaths) {
    form.files.add(
      MapEntry(
        'files',
        await MultipartFile.fromFile(path),
      ),
    );
  }

  return dio.post(
    '/api/v1/tasks/$taskId/attachments/',
    data: form,
  );
}
```

---

## Attachment object maydonlari

| Field | Type | Izoh |
|---|---|---|
| `id` | number | Attachment ID (delete uchun) |
| `file_url` | string | To‘liq URL (ko‘rsatish / download) |
| `original_name` | string | Asl fayl nomi |
| `content_type` | string | MIME (`image/png`, `application/pdf`, …) |
| `size` | number | Bayt |
| `created_at` | string | ISO datetime |

---

## UI oqim (tavsiya)

```text
1. Task yaratish (POST /tasks/) → task id olish
2. Foydalanuvchi fayllarni tanlaydi (1..N)
3. POST /tasks/{id}/attachments/  (multipart, field: files)
4. Response dagi attachments ni UI da ko‘rsatish
5. O‘chirish: DELETE /tasks/{id}/attachments/{attachment_id}/
```

Eski bitta rasm maydoni `image` / `image_url` ham ishlaydi. **Ko‘p fayl uchun faqat attachments API** ishlating.

---

## Checklist

- [ ] `Content-Type` ni qo‘lda `application/json` qilib yubormang (client o‘zi multipart boundary qo‘yadi)
- [ ] Field nomi: `files` (bir necha marta)
- [ ] `201` → `count` + `attachments[]` o‘qing (bitta object emas)
- [ ] Delete uchun `attachment.id` saqlang
- [ ] Logout / 401 bo‘lsa token refresh
