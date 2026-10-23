#!/bin/bash
# Запуск портала PORTUS (Бэкенд FastAPI + Фронтенд React)

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"

echo "========================================================"
echo "   Запуск PORTUS Driver Recruitment Portal (LT / LV)    "
echo "========================================================"

# Запуск Бэкенда FastAPI
echo "[1/2] Запуск FastAPI бэкенда на http://localhost:8000..."
cd "$DIR/backend"
source .venv/bin/activate
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload &
BACKEND_PID=$!

# Запуск Фронтенда Vite
echo "[2/2] Запуск React фронтенда на http://localhost:5173..."
cd "$DIR/frontend"
npm run dev &
FRONTEND_PID=$!

echo ""
echo "✅ Портал успешно запущен!"
echo "👉 Анкета для водителей: http://localhost:5173"
echo "👉 HR Кабинет менеджера: http://localhost:5173 (кнопка 'HR Кабинет')"
echo "👉 Документация API:     http://localhost:8000/docs"
echo ""
echo "Для остановки нажмите Ctrl+C"

trap "kill $BACKEND_PID $FRONTEND_PID; exit" INT TERM
wait
