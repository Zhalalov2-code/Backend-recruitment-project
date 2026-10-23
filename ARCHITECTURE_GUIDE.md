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
│   │   │   │   ├── auth.ts               # Типы авторизации (User, LoginCredentials, RegisterData)
│   │   │   │   ├── application.ts        # Типы анкеты (FormData, AddressItem, WorkItem, VisaItem)
│   │   │   │   └── index.ts              # Реэкспорт типов
│   │   │   ├── stores/                   # Глобальные persistent-хранилища (Zustand + LocalStorage)
│   │   │   │   ├── useAuthStore.ts       # Сессия, токен и роль авторизованного пользователя
│   │   │   │   ├── useFormStore.ts       # Сохранение текущего шага, экрана и всех полей анкеты
│   │   │   │   └── index.ts              # Реэкспорт сторов
│   │   │   ├── constants/                # Константы приложения
│   │   │   │   └── countries.ts          # Реестр 48 стран безопасности Литвы (LT, EN, RU)
│   │   │   └── ui/                       # Общие UI-компоненты
│   │   │       ├── Header.tsx            # Навигационная шапка (Анкета / HR Кабинет / Вход)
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
│   │   │   ├── admin/                    # Фича: Панель HR рекрутера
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
    │   │   └── security.py               # Заготовки для хеширования паролей (bcrypt) и JWT токенов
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
    ├── test_submission.py                # Скрипт автоматического тестирования эндпоинтов
    └── requirements.txt                  # Зависимости Python
```

---

## 🔐 1. Единая аутентификация (`AuthPage.tsx`)

По вашему требованию:
* **Убрано разделение на отдельные вкладки для водителей и HR**.
* Вход и регистрация сделаны **в одной форме для всех пользователей**:
  - **Вход (Login)**: Ввод `Email или телефон` + `Пароль`.
  - **Регистрация (Register)**: Поля `ФИО`, `Email`, `Номер телефона`, `Пароль`, `Подтверждение пароля`, галочка согласия на обработку данных.
* Вёрстка адаптивная, с красивыми состояниями фокуса, переключателем видимости пароля (иконка глаза), сообщениями об успехе/ошибке и быстрой ссылкой возврата к анкете.

---

## 🧭 2. Маршруты API (Swagger UI: `http://localhost:8000/docs`)

Все эндпоинты разделены по контроллерам в `backend/app/api/v1/endpoints/`:

| Метод | URL | Описание | Модуль |
|---|---|---|---|
| `GET` | `/health` | Проверка здоровья сервера | `main.py` |
| `POST` | `/api/v1/auth/register` | Единая регистрация пользователя | `endpoints/auth.py` |
| `POST` | `/api/v1/auth/login` | Единый вход в систему и получение токена | `endpoints/auth.py` |
| `GET` | `/api/v1/auth/me` | Данные текущего авторизованного пользователя | `endpoints/auth.py` |
| `GET` | `/api/v1/countries` | Список 48 стран безопасности Литвы | `endpoints/countries.py` |
| `POST` | `/api/v1/applications/` | Создание и сохранение новой анкеты | `endpoints/applications.py` |
| `GET` | `/api/v1/applications/` | Получение списка всех поданных анкет (для HR) | `endpoints/applications.py` |
| `GET` | `/api/v1/applications/{id}/pdf/questionnaire` | Скачивание PDF анкеты (Анкета 1) | `endpoints/applications.py` |
| `GET` | `/api/v1/applications/{id}/pdf/declaration` | Скачивание PDF декларации 48 стран (Анкета 2) | `endpoints/applications.py` |

*(Для обратной совместимости роуты также продублированы с префиксом `/api/...`)*.

---

## 🛠️ 3. Пошаговая инструкция для написания логики

Когда вы будете готовы писать логику самостоятельно:

### Шаг 1. Реализация хеширования паролей и токенов (Бэкенд)
1. Откройте `backend/app/core/security.py`.
2. Подключите хеширование с помощью `bcrypt` или `passlib`:
   ```python
   import bcrypt

   def get_password_hash(password: str) -> str:
       return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

   def verify_password(plain_password: str, hashed_password: str) -> bool:
       return bcrypt.checkpw(plain_password.encode('utf-8'), hashed_password.encode('utf-8'))
   ```
3. Реализуйте создание JWT токена в `create_access_token(data: dict)`.
4. В `backend/app/api/v1/endpoints/auth.py`:
   - В `register`: хешируйте пароль перед сохранением в БД: `hashed_password = get_password_hash(payload.password)`.
   - В `login`: ищите пользователя по email и проверяйте пароль через `verify_password`.

### Шаг 2. Связка авторизации на фронтенде
1. В `frontend/src/features/auth/components/AuthPage.tsx`:
   - При отправке формы входа делайте запрос:
     ```ts
     const response = await fetch('http://localhost:8000/api/v1/auth/login', {
       method: 'POST',
       headers: { 'Content-Type': 'application/json' },
       body: JSON.stringify({ email: loginEmail, password: loginPassword })
     });
     const data = await response.json();
     localStorage.setItem('token', data.access_token);
     ```
   - При отправке формы регистрации делайте запрос на `/api/v1/auth/register`.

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
