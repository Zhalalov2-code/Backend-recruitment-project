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
6. **Встроенный кабинет менеджера (HR Dashboard)**:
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

### Доступные адреса бэкенда:
- **API Swagger Документация**: `http://<IP-сервера>:8000/docs`
- **Проверка здоровья (Healthcheck)**: `http://<IP-сервера>:8000/health`
- **Медиафайлы и документы**: `http://<IP-сервера>:8000/uploads/`
- **WebSocket для уведомлений**: `ws://<IP-сервера>:8000/ws`

### Управление Docker:
```bash
# Просмотр логов бэкенда
docker compose logs -f backend

# Остановка контейнеров
docker compose down
```

Перед запуском публичного сервиса настройте HTTPS reverse proxy и firewall; не публикуйте PostgreSQL-порт наружу.

---

## 🌐 Развертывание фронтенда на Netlify

Frontend находится в отдельном GitHub-репозитории. Его workflow запускает lint и production build на pull request и публикует сайт в Netlify после push в `main`. Добавьте в настройках GitHub Actions:

- Repository variables: `NETLIFY_SITE_ID`, `VITE_API_URL` (например, `https://api.portus.eu`), `VITE_WS_URL` (например, `wss://api.portus.eu/ws`).
- Repository secret: `NETLIFY_AUTH_TOKEN`.

Отключите параллельную Git-интеграцию/автопубликацию Netlify, если сайт подключен к тому же репозиторию напрямую. SPA-маршрутизация настроена файлом `public/_redirects`.

## 🚀 Автоматический деплой бэкенда

Workflow для отдельного backend-репозитория собирает контейнер и публикует его в GitHub Container Registry при push в `main`, затем обновляет сервис на VPS по SSH. Добавьте в репозиторий secrets:

- `VPS_HOST`, `VPS_USER`, `VPS_SSH_KEY`, `VPS_SSH_FINGERPRINT`, `VPS_DEPLOY_PATH`.
- `GHCR_USERNAME` и `GHCR_TOKEN` с правом `read:packages` для входа VPS в приватный GitHub Container Registry.

На VPS заранее установите Docker Compose, создайте `VPS_DEPLOY_PATH`, положите туда `docker-compose.yml` и заполненный `.env` (по образцу `.env.docker.example`) и убедитесь, что SSH-пользователь может выполнять Docker-команды. Для первого старта запустите в этой директории `docker compose up -d db`. После этого деплой из `main` будет обновлять backend-контейнер, не перезапуская PostgreSQL.

---

## 💻 Локальный запуск бэкенда без Docker

Выполняйте команды из корня backend-репозитория:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Swagger UI: [http://localhost:8000/docs](http://localhost:8000/docs). Для frontend см. README его отдельного репозитория.
