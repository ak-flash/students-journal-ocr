#!/usr/bin/env bash
# Автоматическое развёртывание Students Journal OCR в Docker одной командой.
#
#   ./scripts/deploy.sh              # приложение на SQLite (OCR — внешний API из .env)
#   ./scripts/deploy.sh --no-build   # без пересборки образа
#   ./scripts/deploy.sh --down       # остановить и удалить контейнеры (данные в volume сохраняются)
#
# Скрипт сам: проверяет Docker, создаёт .env из .env.example, собирает образ
# (ставит Python-зависимости), поднимает контейнеры, применяет миграции Alembic
# (entrypoint контейнера) и ждёт, пока /api/health ответит 200.
set -euo pipefail

DO_BUILD=1
DO_DOWN=0

usage() {
  sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'
}

for arg in "$@"; do
  case "$arg" in
    --no-build) DO_BUILD=0 ;;
    --down) DO_DOWN=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Неизвестный аргумент: $arg (см. --help)" >&2; exit 2 ;;
  esac
done

cd "$(dirname "$0")/.."

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker не найден. Установите Docker Desktop (Windows/macOS) или Docker Engine (Linux) и повторите." >&2
  exit 1
fi
if ! docker info >/dev/null 2>&1; then
  echo "Docker daemon не запущен. Запустите Docker Desktop / службу docker и повторите." >&2
  exit 1
fi
if ! docker compose version >/dev/null 2>&1; then
  echo "Плагин 'docker compose' не найден (нужен Docker Compose v2)." >&2
  exit 1
fi

if [ "$DO_DOWN" = "1" ]; then
  docker compose down
  echo "Стек остановлен. Данные остались в volume students-rating_app_data."
  exit 0
fi

if [ ! -f .env ]; then
  cp .env.example .env
  echo "Создан .env из .env.example (заполните OPENAI_API_KEY и при необходимости второго провайдера)"
fi

APP_PORT="$(grep -E '^APP_PORT=' .env | tail -1 | cut -d= -f2 | tr -d '\r' || true)"
APP_PORT="${APP_PORT:-8000}"

echo "==> Сборка образа (первый раз ~1-2 мин: установка зависимостей)"
if [ "$DO_BUILD" = "1" ]; then
  docker compose build
fi

echo "==> Запуск контейнеров"
docker compose up -d

echo "==> Ожидание готовности http://localhost:${APP_PORT}/api/health"
ready=0
for _ in $(seq 1 60); do
  if curl -fsS "http://localhost:${APP_PORT}/api/health" >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 2
done
if [ "$ready" != "1" ]; then
  echo "Приложение не ответило за 120с. Логи:" >&2
  docker compose logs app --tail 40 >&2 || true
  exit 1
fi

echo
echo "Готово: http://localhost:${APP_PORT}"
echo "Проверьте готовность OCR в индикаторе окружения (кнопка «Проверить провайдеров»)."
echo "Полезное:"
echo "  docker compose ps                 # статус"
echo "  docker compose logs -f app        # логи приложения"
echo "  ./scripts/deploy.sh --down        # остановить (данные сохраняются)"
