# Security notes (PORTUS backend)

Кратко, что уже закрыто и как пользоваться.

## Auth на анкетах
- `GET /applications` — только manager/admin
- `GET /applications/{id}`, PDF, update/cancel/restore — владелец или manager/admin
- `PATCH .../status` — только manager/admin
- `POST /applications` — можно без токена (подача анкеты)

Роль берётся из **БД**, не только из JWT.

## Медиа
Публичный `/uploads` отключён. Файлы только через:

`GET /api/v1/media?path=/uploads/applications/app_1/passport.jpg&token=JWT`

или Bearer-заголовок.

## WebSocket
Только с токеном: `ws://host/ws?token=JWT`  
В событиях нет email/телефона/ФИО — клиент сам перезагружает список.

## Конфиг
- `SECRET_KEY` обязателен (или `ALLOW_INSECURE_DEFAULTS=true` только локально)
- `CORS_ORIGINS` — список доменов, не `*`
- SMTP (`SMTP_HOST` / `SMTP_USER` / `SMTP_PASSWORD`) — для email офлайн-чата; пароль не коммитить
- Postgres в Docker слушает `127.0.0.1:5433`

## Тесты ACL
```bash
.venv/bin/pytest tests/test_acl.py -q
```
