# Otter — «Написать нам» / Support email

> Endpoint: `POST /api/v1/help/` (JWT kerak)  
> Qabul qiluvchi: `SUPPORT_EMAIL` (default `nab1985nab@gmail.com`)

## Behavior

1. Ticket `HelpRequest` DB ga yoziladi (Admin → Запросы в поддержку).
2. Email `SUPPORT_EMAIL` ga yuboriladi (SMTP).
3. `Reply-To` = foydalanuvchi email (javob berish oson).
4. SMTP xato bo‘lsa — API baribir **201** qaytaradi, xato logga tushadi.

## Env (prod `.env`)

```env
EMAIL_HOST_USER=...
EMAIL_HOST_PASSWORD=...   # Gmail App Password
DEFAULT_FROM_EMAIL=...
SUPPORT_EMAIL=nab1985nab@gmail.com
```

Bir nechta manzil: `SUPPORT_EMAIL=a@x.com,b@y.com`

## Body

```json
{ "message": "Текст обращения" }
```

Multipart: `message` + ixtiyoriy `screenshot`.
