#!/bin/bash
# Запуск API PORTUS (FastAPI). Опционально — фронтенд, если есть каталог frontend/.

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"

echo "========================================================"
echo "   Запуск PORTUS Driver Recruitment Portal (LT / LV)    "
echo "========================================================"

# Запуск Бэкенда FastAPI из корня репозитория
echo "[1/2] Запуск FastAPI бэкенда на http://localhost:8000..."
cd "$DIR"
if [ -f "$DIR/.venv/bin/activate" ]; then
  # shellcheck disable=SC1091
  source "$DIR/.venv/bin/activate"
elif [ -f "$DIR/venv/bin/activate" ]; then
  # shellcheck disable=SC1091
  source "$DIR/venv/bin/activate"
fi
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload &
BACKEND_PID=$!

FRONTEND_PID=""
if [ -d "$DIR/frontend" ]; then
  echo "[2/2] Запуск React фронтенда на http://localhost:5173..."
  cd "$DIR/frontend"
  npm run dev &
  FRONTEND_PID=$!
else
  echo "[2/2] Каталог frontend/ не найден — пропускаем фронтенд."
fi

echo ""
echo "✅ API запущен!"
echo "👉 Документация API:     http://localhost:8000/docs"
if [ -n "$FRONTEND_PID" ]; then
  echo "👉 Анкета / кабинет:     http://localhost:5173"
fi
echo ""
echo "Для остановки нажмите Ctrl+C"

cleanup() {
  kill "$BACKEND_PID" 2>/dev/null || true
  if [ -n "$FRONTEND_PID" ]; then
    kill "$FRONTEND_PID" 2>/dev/null || true
  fi
  exit
}
trap cleanup INT TERM
wait
