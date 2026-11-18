# PORTUS — Портал найма водителей и подачи на ВНЖ Литвы (MIGRIS)

## Масштабируемая модульная архитектура проекта и руководство разработчика

Данный проект полностью переведён на профессиональную модульную архитектуру уровня Enterprise, подготовленную для масштабирования:
1. **Frontend**: React 19 + TypeScript + Tailwind CSS v4 + Vite + Zustand + Axios + Lucide Icons (Feature-Based Architecture).
2. **Backend**: FastAPI (Python 3.14) + SQLAlchemy + Pydantic v2 + ReportLab (Clean Modular Architecture).

Вся вёрстка сохранена чистой, логика валидации отвязана, чтобы вы могли настроить всё под свои бизнес-правила.
Форма входа и регистрации сделана **единой для всех пользователей** (водителей, сотрудников, кандидатов).

---

## 📁 Дерево структуры проекта

```
portus litva and latvia/
├── start.sh                              # Скрипт одновременного запуска бэкенда (:8000) и фронтенда (:5173)
├── ARCHITECTURE_GUIDE.md                 # Данное подробное руководство
│
├── frontend/                             # React приложение (Feature-Sliced / Modular)
│   ├── src/
│   │   ├── shared/                       # Переиспользуемый уровень приложения
│   │   │   ├── types/                    # Интерфейсы TypeScript
│   │   │   │   ├── auth.ts               # Типы авторизации (AuthSession, UserProfile)
│   │   │   │   ├── application.ts        # Типы анкеты (FormData, AddressItem, WorkItem, VisaItem)
│   │   │   │   └── index.ts              # Реэкспорт типов
│   │   │   ├── stores/                   # Глобальные persistent-хранилища (Zustand + LocalStorage)
│   │   │   │   ├── useAuthStore.ts       # Сессия, токен и роль авторизованного пользователя
│   │   │   │   ├── useFormStore.ts       # Сохранение текущего шага, экрана и всех полей анкеты
│   │   │   │   └── index.ts              # Реэкспорт сторов
│   │   │   ├── constants/                # Константы приложения
│   │   │   │   └── countries.ts          # Реестр 48 стран безопасности Литвы (LT, EN, RU)
│   │   │   └── ui/                       # Общие UI-компоненты
│   │   │       ├── Header.tsx            # Навигационная шапка (Анкета / Кабинет менеджера / Вход)
│   │   │       ├── ProgressBar.tsx       # Интерактивный прогресс 6 шагов
│   │   │       └── SignaturePad.tsx      # Canvas для рисования подписи пальцем/мышью
│   │   │
│   │   ├── features/                     # Модули бизнес-фич (Feature-Driven)
│   │   │   ├── auth/                     # Фича: Единая авторизация
│   │   │   │   └── components/
│   │   │   │       └── AuthPage.tsx      # Единая страница Входа и Регистрации (для всех)
│   │   │   ├── application/              # Фича: Подача анкеты кандидата
│   │   │   │   ├── components/
│   │   │   │   │   ├── Step1_Personal.tsx      # Шаг 1: Личные данные, пошлина, контакты
│   │   │   │   │   ├── Step2_Addresses.tsx     # Шаг 2: Адрес выезда и история адресов за 10 лет
│   │   │   │   │   ├── Step3_EducationWork.tsx # Шаг 3: Диплом и опыт работы (до 3 мест)
│   │   │   │   │   ├── Step4_MigrationVisa.tsx # Шаг 4: Визы за 5 лет, отказы, убежище
│   │   │   │   │   ├── Step5_Countries48.tsx   # Шаг 5: Официальный список 48 стран + подпись
│   │   │   │   │   ├── Step6_ReviewSubmit.tsx  # Шаг 6: Итоговый обзор перед отправкой
│   │   │   │   │   └── ApplicationDetailModal.tsx # Полноэкранное досье анкеты (печать, подпись, 48 стран)
│   │   │   │   └── utils/
│   │   │   │       ├── validation.ts           # Простая пошаговая валидация (без сторонних библиотек)
│   │   │   │       └── api.ts                  # Простая функция отправки анкеты на FastAPI бэкенд
│   │   │   ├── admin/                    # Фича: Панель менеджера
│   │   │   │   └── components/
│   │   │   │       └── AdminDashboard.tsx      # Кабинет рекрутера со списком заявок и сменой статусов
│   │   │   └── dashboard/                # Фича: Кабинет водителя / соискателя
│   │   │       └── components/
│   │   │           └── UserDashboard.tsx       # Личный кабинет водителя: поданные заявки, статусы, таймлайн
│   │   │
│   │   ├── App.tsx                       # Контейнер переключения представлений ('form' | 'admin' | 'auth')
│   │   ├── main.tsx                      # Точка входа Vite
│   │   ├── index.css                     # Стили Tailwind
│   │   └── App.css
│   ├── package.json
│   ├── tsconfig.json
│   └── vite.config.ts
│
└── backend/                              # FastAPI бэкенд (Clean Layered Architecture)
    ├── app/
    │   ├── core/                         # Ядро приложения и глобальные настройки
    │   │   ├── config.py                 # Pydantic Settings, переменные окружения (.env), пути
    │   │   ├── database.py               # SQLAlchemy Engine, SessionLocal, get_db() dependency
    │   │   └── security.py               # Проверка JWT с подтвержденной Firebase-идентичностью
    │   │
    │   ├── models/                       # Модели таблиц базы данных (SQLAlchemy ORM)
    │   │   ├── base.py                   # DeclarativeBase класс
    │   │   ├── user.py                   # Таблица users (id, email, phone, full_name, role, etc.)
    │   │   └── application.py            # Таблица applications (все 14 пунктов + 48 стран)
    │   │
    │   ├── schemas/                      # Схемы валидации и сериализации (Pydantic v2)
    │   │   ├── user.py                   # UserRegister, UserLogin, UserResponse, Token
    │   │   ├── application.py            # ApplicationCreate, ApplicationResponse, ApplicationListItem
    │   │   └── country.py                # CountryItem
    │   │
    │   ├── services/                     # Бизнес-сервисы
    │   │   └── pdf_service.py            # Сервис генерации PDF бланков (ReportLab)
    │   │
    │   ├── data/                         # Статические данные и справочники
    │   │   └── countries.py              # Официальный справочник 48 стран
    │   │
    │   ├── api/                          # Маршрутизация REST API
    │   │   └── v1/
    │   │       ├── router.py             # Главный сборщик v1 роутов
    │   │       └── endpoints/
    │   │           ├── auth.py           # /api/v1/auth (register, login, me)
    │   │           ├── applications.py   # /api/v1/applications (создание, список, PDF)
    │   │           └── countries.py      # /api/v1/countries (список 48 стран)
    │   │
    │   └── main.py                       # Точка входа FastAPI приложения, CORS, подключение роутеров
    ├── portal.db                         # SQLite база данных
    ├── tests/                            # pytest (ACL, chat, …)
    └── requirements.txt                  # Зависимости Python
```

---

## 🔐 1. Единая аутентификация (`AuthPage.tsx`)

Регистрацию и вход выполняет Firebase Authentication на frontend. Backend принимает Firebase ID token, проверяет его подпись и `email_verified`, затем создаёт локальный профиль и возвращает JWT для API. До подтверждения email токен приложения не выдаётся. Роли и профиль хранятся в backend; роль при регистрации всегда `user`.

---

## 🧭 2. Маршруты API (Swagger UI: `http://localhost:8000/docs`)

Актуальные эндпоинты (см. также `SECURITY_NOTES.md`):

| Метод | URL | Кто | Описание |
|---|---|---|---|
| `GET` | `/health` | все | Healthcheck |
| `POST` | `/api/v1/auth/firebase` | все | Firebase ID token → JWT |
| `GET` | `/api/v1/auth/me` | user | Профиль |
| `GET` | `/api/v1/countries` | все | 48 стран |
| `POST` | `/api/v1/applications` | опционально auth | Подача анкеты |
| `GET` | `/api/v1/applications` | manager/admin | Все анкеты |
| `GET` | `/api/v1/applications/my` | user | Мои анкеты |
| `GET` | `/api/v1/applications/{id}` | владелец/менеджер | Детали |
| `PATCH` | `/api/v1/applications/{id}/status` | manager/admin | Статус |
| `GET` | `/api/v1/applications/{id}/declaration-pdf` | владелец/менеджер | PDF 48 стран |
| `GET` | `/api/v1/applications/{id}/dossier-pdf` | владелец/менеджер | PDF досье |
| `GET` | `/api/v1/media?path=&token=` | владелец/менеджер | Защищённые файлы |
| `WS` | `/ws?token=` | user | Realtime без ПДн в payload |

Роуты продублированы с префиксом `/api/...`.

---

## 🛠️ 3. Интеграция Firebase на фронтенде

1. Включите Email/Password provider и шаблон подтверждения email в Firebase Console.
2. На frontend регистрируйте пользователя через Firebase Client SDK, отправляйте письмо подтверждения и не открывайте приложение до `emailVerified`.
3. После подтверждения получите свежий Firebase ID token через SDK и отправьте `POST /api/v1/auth/firebase` с JSON `{ "id_token": "...", "full_name": "...", "phone": "..." }`.
4. Сохраните возвращённый `access_token` для запросов backend API. Он действителен не дольше 60 минут; обновляйте его повторным обменом свежего Firebase ID token.
5. Backend должен быть настроен через `FIREBASE_PROJECT_ID` и `FIREBASE_SERVICE_ACCOUNT_JSON` (либо Application Default Credentials). Никогда не передавайте service account key в frontend.

Пароль, сброс пароля и отправка verification email обрабатываются Firebase. `POST /api/v1/auth/register` и `/login` возвращают `410 Gone`; смена email должна выполняться Firebase с подтверждением нового адреса.

### Шаг 3. Сохранение анкеты водителя в базу
1. В `frontend/src/App.tsx` в функции `handleSubmit`:
   ```ts
   const handleSubmit = async () => {
     const response = await fetch('http://localhost:8000/api/v1/applications/', {
       method: 'POST',
       headers: { 'Content-Type': 'application/json' },
       body: JSON.stringify(formData)
     });
     const result = await response.json();
     alert('Анкета успешно сохранена! Номер заявки: ' + result.id);
   };
   ```

### Шаг 4. Доработка генерации PDF
1. В `backend/app/services/pdf_service.py` описаны функции:
   - `generate_migris_questionnaire_pdf(app_data)`
   - `generate_declaration_48_pdf(app_data)`
2. В файле уже настроено подключение системных шрифтов с поддержкой кириллицы и литовских символов (`Arial Unicode.ttf`). Добавьте отрисовку нужных полей по сетке с помощью ReportLab `canvas`.

---

## 🚀 Запуск проекта

Для удобного запуска одной командой используйте:
```bash
cd "/Users/zhalalov2/Desktop/portus litva and latvia"
./start.sh
```

Либо запускайте раздельно в двух терминалах:
1. **Бэкенд**:
   ```bash
   cd "/Users/zhalalov2/Desktop/portus litva and latvia/backend"
   .venv/bin/uvicorn app.main:app --reload --port 8000
   ```
2. **Фронтенд**:
   ```bash
   cd "/Users/zhalalov2/Desktop/portus litva and latvia/frontend"
   npm run dev
   ```

* Веб-приложение доступно по адресу: **http://localhost:5173**
* Интерактивная документация Swagger: **http://localhost:8000/docs**
