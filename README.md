# PORTUS — Портал найма водителей и подачи на ВНЖ Литвы (MIGRIS)

Цифровизированный веб-сервис для приема анкет водителей-международников на получение временного вида на жительство (ВНЖ) в Литве.

## Решенные проблемы
1. **Защита от неполного заполнения («Step Gatekeeper»)**:
   - Водитель физически не может перейти на следующий шаг или отправить анкету, если не заполнил обязательные поля (email, телефон, дата семейного положения, история адресов за 10 лет, периоды по странам, фото документов и подпись).
   - Подсветка ошибок в реальном времени с точными подсказками.
2. **Умная фотокамера с трафаретами (Smart Stencil Camera)**:
   - Видоискатель с контурной рамкой и подсказками под конкретный тип документа (паспорт, водительские права с обеих сторон, справка о несудимости, виза / ВНЖ).
   - Поддержка переключения камер (фронтальная / тыловая) и фонарика (torch).
3. **Официальный бланк 48 стран Департамента миграции Литвы**:
   - Автоматическая генерация официального двуязычного PDF-документа (*«Sąrašas užsienio valstybių, kuriose...»*) с реальной подписью водителя, нарисованной на экране смартфона.
4. **Автосохранение черновика (LocalStorage)**:
   - Если у водителя разрядится телефон или пропадет интернет, введенные данные не потеряются.
5. **Сводное досье MIGRIS**:
   - Менеджер получает аккуратный PDF со всеми 14 вопросами, готовый для быстрого внесения в государственную систему MIGRIS.
6. **Встроенный кабинет менеджера**:
   - Просмотр всех поступивших анкет, фильтрация по статусам, просмотр прикрепленных фото документов, скачивание сгенерированных PDF.

---

## Архитектура
* **Backend**: Python 3.12+ + FastAPI + PostgreSQL 16 (SQLAlchemy ORM) + WebSockets + JWT Auth + ReportLab (DejaVuSans Cyrillic) + Pillow в Docker.
* **Frontend**: React 19 + TypeScript + Vite + Tailwind CSS v4 + Zustand + Axios + WebSockets + Lucide Icons (хостинг на Netlify).

---

## 🐳 Развертывание бэкенда через Docker (Сервер / VPS)

Бэкенд и PostgreSQL 16 запускаются из каталога `backend`:

```bash
# Скопировать пример конфигурации и задать собственные пароли и секреты
cp .env.docker.example .env

# Собрать образ и запустить сервисы
docker compose up -d --build
```

Используйте длинный случайный `SECRET_KEY`, задайте одинаковый `POSTGRES_PASSWORD` и пароль в `DATABASE_URL`, а в `CORS_ORIGINS` перечислите домены frontend через запятую. Пароль в URL должен состоять из URL-безопасных символов. PostgreSQL не публикуется на хост; данные БД, загрузки и PDF хранятся в отдельных Docker volumes.

### Доступные адреса
- **Nginx Proxy Manager (админка)**: `http://<IP-сервера>:81`  
  Первый вход: `admin@example.com` / `changeme` — сразу смените пароль.
- **Backend локально на сервере**: `http://127.0.0.1:8000` (не открыт в интернет)
- **Публичный API** — через NPM, например `https://api.portus-logistics.de`

### Настройка Proxy Host в NPM
1. DNS A-запись домена API → IP VPS.
2. В NPM: **Hosts → Proxy Hosts → Add Proxy Host**
   - Domain: `api.portus-logistics.de` (ваш домен)
   - Scheme: `http`
   - Forward Hostname / IP: `backend`
   - Forward Port: `8000`
   - включить **Websockets Support** (нужно для `/ws`)
   - включить **Block Common Exploits**
3. Вкладка **SSL**: Request a new SSL Certificate (Let's Encrypt), Force SSL, HTTP/2.
4. В `.env` backend:
   - `CORS_ORIGINS=https://ваш-фронт.netlify.app` (или домен фронта)
   - `FRONTEND_URL=https://ваш-фронт...`
5. На фронте (Netlify / GitHub Actions):  
   `VITE_API_URL=https://api.portus-logistics.de`  
   `VITE_WS_URL=wss://api.portus-logistics.de/ws`

Firewall: откройте **80, 443, 81**; PostgreSQL и `8000` наружу не публикуйте.

### Управление Docker:
```bash
# Просмотр логов бэкенда
docker compose logs -f backend

# Логи Nginx Proxy Manager
docker compose logs -f nginx-proxy-manager

# Остановка контейнеров
docker compose down
```

### Чат (API)

REST + WebSocket вокруг заявки (`application_id` = один тред):

| Метод | Путь | Назначение |
|--------|------|------------|
| `GET` | `/api/v1/chat/threads` | Список чатов текущего пользователя |
| `POST` | `/api/v1/chat/threads` | Открыть пустой чат с контактом (`user_id`, опционально `application_id`) |
| `GET` | `/api/v1/chat/contacts` | Контакты для «нового чата» |
| `DELETE` | `/api/v1/chat/threads/{id}` | **Жёсткое** удаление: сообщения, курсоры прочтения и файлы `chat_*` |
| `GET/POST` | `/api/v1/chat/threads/{id}/messages` | История / отправка |
| `POST` | `/api/v1/chat/threads/{id}/read` | Отметить прочитанным + live unread |

Поведение:

- **Менеджеры**: inbox по заявкам, `contacts` + `POST /threads` для открытия чата с водителем.
- **Водители**: один support-чат по последней заявке, без выбора контакта; первый ответивший менеджер записывается в `peer_user_id` и показывается в шапке.
- В списке/шапке — **имя аккаунта контакта** (`User.full_name` / `peer_user_id`), не имя из формы анкеты.
- Удаление чата жёстко чистит сообщения/курсоры; у водителя пустой support-тред снова доступен.
- PDF можно открыть с `?token=` JWT, если браузер не шлёт `Authorization`.

WS-события: `CHAT_MESSAGE`, `CHAT_UNREAD`, `CHAT_MESSAGE_UPDATED`, `CHAT_MESSAGE_DELETED`, `CHAT_THREAD_CLEARED`, `CHAT_READ`, `CHAT_TYPING` (клиент → сервер → пиры; ACL + per-user rate limit + heartbeat dedupe; `false` на disconnect).

### Email при офлайн-чате

Если получатель не подключён по WebSocket, backend шлёт письмо на его email (SMTP). В From подставляется имя отправителя сообщения (или `SMTP_FROM_NAME`). В `.env` задайте:

```bash
FRONTEND_URL=https://portus.lt
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_USER=...
SMTP_PASSWORD=...
SMTP_FROM=info@portus.lt
SMTP_FROM_NAME=PORTUS
SMTP_TLS=true
# CHAT_EMAIL_THROTTLE_MINUTES=15
```

Без `SMTP_HOST` чат работает как раньше, письма просто не отправляются. Не чаще одного письма на пару (получатель + заявка) за окно throttle. Учётка SMTP должна иметь право Send As для адреса `SMTP_FROM`.

### Firebase Authentication

В Firebase Console создайте проект, включите провайдер **Email/Password** и настройте письмо подтверждения. Для backend укажите `FIREBASE_PROJECT_ID` и credentials сервисного аккаунта в `FIREBASE_SERVICE_ACCOUNT_JSON` (JSON в одну строку) в `.env` или секретах окружения. Вместо JSON можно использовать Application Default Credentials; сервисному аккаунту нужны права Firebase Authentication. Не коммитьте приватный ключ.

Frontend регистрирует пользователя и отправляет письмо через Firebase Client SDK. Только после подтверждения email он отправляет Firebase ID token на `POST /api/v1/auth/firebase`; backend проверяет подпись токена и `email_verified`, создаёт локальный профиль и возвращает JWT для API. Старые `POST /api/v1/auth/register` и `/api/v1/auth/login` отключены. Firebase-проект должен быть настроен до включения новой авторизации на frontend.

---

## 🌐 Развертывание фронтенда на Netlify

Frontend находится в отдельном GitHub-репозитории. Его workflow запускает lint и production build на pull request и публикует сайт в Netlify после push в `main`. Добавьте в настройках GitHub Actions:

- Repository variables: `NETLIFY_SITE_ID`, `VITE_API_URL` (например, `https://api.portus.eu`), `VITE_WS_URL` (например, `wss://api.portus.eu/ws`).
- Repository secret: `NETLIFY_AUTH_TOKEN`.

Отключите параллельную Git-интеграцию/автопубликацию Netlify, если сайт подключен к тому же репозиторию напрямую. SPA-маршрутизация настроена файлом `public/_redirects`.

## 🚀 Автоматический деплой бэкенда

При push в `main` GitHub Actions проверяет проект, затем подключается к VPS по SSH, обновляет checkout из `origin/main` и пересобирает Compose-стек. Добавьте в Repository secrets:

- `VPS_HOST` — адрес VPS.
- `VPS_USER` — SSH-пользователь.
- `VPS_PASSWORD` — пароль SSH-пользователя.

На VPS установите Docker Compose и клонируйте репозиторий в `/home/zhalalov2/backend-recruitment-project`. В этой папке создайте заполненный `.env` по образцу `.env.docker.example`; SSH-пользователь должен иметь доступ к репозиторию для `git pull` и право выполнять Docker-команды. Деплой выполняет `docker compose down`, затем `docker compose up -d --build`: контейнеры перезапускаются, но данные в именованных Docker volumes сохраняются.

---

## 💻 Локальный запуск бэкенда без Docker

Выполняйте команды из корня backend-репозитория:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Перед использованием Firebase-входа заполните `FIREBASE_PROJECT_ID` и `FIREBASE_SERVICE_ACCOUNT_JSON` в `.env`.

Swagger UI: [http://localhost:8000/docs](http://localhost:8000/docs). Для frontend см. README его отдельного репозитория.

### Тесты

```bash
source .venv/bin/activate
pytest tests/test_chat.py -q
pytest tests/ -q
```

`tests/test_chat.py` покрывает ACL чата, unread/mark-read, email офлайн-получателю, CRUD сообщений, имя контакта в списке (в т.ч. когда `Application.full_name` ≠ имя аккаунта), сохранение пустого треда, `peer_user_id` и жёсткое удаление чата из БД.
