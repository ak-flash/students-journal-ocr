#!/usr/bin/env bash
# Развёртывание Students Journal OCR в Docker одной командой (Linux/macOS/Git Bash).
#
#   ./scripts/deploy.sh                 # git pull + бэкап БД + сборка + запуск + healthcheck
#   ./scripts/deploy.sh --no-pull       # без обновления кода из git
#   ./scripts/deploy.sh --no-build      # без пересборки образа
#   ./scripts/deploy.sh --no-backup     # без бэкапа SQLite перед деплоем
#   ./scripts/deploy.sh --branch main   # переключиться на ветку и обновить её
#   ./scripts/deploy.sh --down          # остановить и удалить контейнеры (данные в volume сохраняются)
#
# Скрипт сам: проверяет Docker, создаёт .env из .env.example, проверяет чистоту
# рабочей копии и делает fast-forward git pull, снимает согласованный бэкап
# SQLite-базы из работающего контейнера, собирает образ, поднимает контейнеры,
# применяет миграции Alembic (entrypoint контейнера) и ждёт, пока /api/health
# ответит 200.
set -euo pipefail

DO_PULL=1
DO_BUILD=1
DO_BACKUP=1
DO_DOWN=0
BRANCH=""

usage() {
  cat <<'EOF'
Развёртывание Students Journal OCR в Docker.

  ./scripts/deploy.sh                 git pull + бэкап БД + сборка + запуск + healthcheck
  ./scripts/deploy.sh --no-pull       без обновления кода из git
  ./scripts/deploy.sh --no-build      без пересборки образа
  ./scripts/deploy.sh --no-backup     без бэкапа SQLite перед деплоем
  ./scripts/deploy.sh --branch main   переключиться на ветку и обновить её
  ./scripts/deploy.sh --down          остановить и удалить контейнеры (данные сохраняются)
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --no-pull) DO_PULL=0 ;;
    --no-build) DO_BUILD=0 ;;
    --no-backup) DO_BACKUP=0 ;;
    --branch)
      if [ $# -lt 2 ]; then
        echo "Для --branch укажите имя ветки (см. --help)" >&2
        exit 2
      fi
      BRANCH="$2"
      shift
      ;;
    --branch=*) BRANCH="${1#*=}" ;;
    --down) DO_DOWN=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Неизвестный аргумент: $1 (см. --help)" >&2; exit 2 ;;
  esac
  shift
done

cd "$(dirname "$0")/.."

env_value() {
  local key="$1"
  grep -E "^${key}=" .env 2>/dev/null | tail -1 | cut -d= -f2- | tr -d '\r' || true
}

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

APP_PORT="$(env_value APP_PORT)"
APP_PORT="${APP_PORT:-8000}"

# --- Обновление кода ----------------------------------------------------------
BEFORE_REV=""
if [ "$DO_PULL" = "1" ]; then
  if [ -d .git ] && command -v git >/dev/null 2>&1; then
    if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
      echo "В рабочей копии есть незакоммиченные изменения:" >&2
      git status --short --untracked-files=no >&2
      echo "Закоммитьте, уберите их или запустите с --no-pull." >&2
      exit 1
    fi
    CURRENT_BRANCH="$(git rev-parse --abbrev-ref HEAD)"
    TARGET_BRANCH="${BRANCH:-$CURRENT_BRANCH}"
    if [ "$TARGET_BRANCH" = "HEAD" ]; then
      echo "Обнаружен detached HEAD. Укажите ветку через --branch <name> или запустите с --no-pull." >&2
      exit 1
    fi
    echo "==> Обновление кода: git pull --ff-only origin ${TARGET_BRANCH}"
    BEFORE_REV="$(git rev-parse --short HEAD)"
    git fetch origin "$TARGET_BRANCH"
    if [ "$TARGET_BRANCH" != "$CURRENT_BRANCH" ]; then
      echo "==> Переключение на ветку ${TARGET_BRANCH}"
      if git show-ref --verify --quiet "refs/heads/${TARGET_BRANCH}"; then
        git checkout "$TARGET_BRANCH"
      else
        git checkout -b "$TARGET_BRANCH" --track "origin/${TARGET_BRANCH}"
      fi
    fi
    git pull --ff-only origin "$TARGET_BRANCH"
    AFTER_REV="$(git rev-parse --short HEAD)"
    if [ "$BEFORE_REV" = "$AFTER_REV" ]; then
      echo "    Код уже актуален (${AFTER_REV})"
    else
      echo "    Обновлено: ${BEFORE_REV} -> ${AFTER_REV}"
    fi
  else
    echo "==> Git-репозиторий не найден — пропускаем git pull"
  fi
fi

# --- Бэкап SQLite перед миграциями и пересборкой ------------------------------
backup_sqlite() {
  local cid stamp dest status
  cid="$(docker compose ps -q app 2>/dev/null || true)"
  if [ -z "$cid" ]; then
    echo "==> Бэкап БД: пропуск (контейнер app ещё не запущен)"
    return
  fi
  if [ "$(docker inspect -f '{{.State.Running}}' "$cid" 2>/dev/null || echo false)" != "true" ]; then
    echo "==> Бэкап БД: пропуск (контейнер app не запущен)"
    return
  fi

  echo "==> Бэкап SQLite из работающего контейнера"
  set +e
  docker compose exec -T app python - <<'PY'
import os
import sqlite3
import sys

src_path = "/app/data/students_rating.sqlite3"
if not os.path.exists(src_path):
    sys.exit(3)
tmp = "/app/data/.deploy-backup.sqlite3"
if os.path.exists(tmp):
    os.remove(tmp)
src = sqlite3.connect(src_path)
dst = sqlite3.connect(tmp)
try:
    src.backup(dst)
finally:
    dst.close()
    src.close()
PY
  status=$?
  set -e
  if [ "$status" = "3" ]; then
    echo "    БД ещё не создана — пропуск"
    return
  fi
  if [ "$status" != "0" ]; then
    echo "Не удалось сделать бэкап БД (код ${status}) — деплой остановлен." >&2
    exit 1
  fi

  mkdir -p backups
  stamp="$(date +%Y%m%d-%H%M%S)"
  dest="backups/deploy-${stamp}.sqlite3"
  docker compose cp "app:/app/data/.deploy-backup.sqlite3" "$dest"
  docker compose exec -T app rm -f /app/data/.deploy-backup.sqlite3 || true
  echo "    Сохранено: ${dest}"

  # Храним последние 5 бэкапов
  ls -1t backups/deploy-*.sqlite3 2>/dev/null | tail -n +6 | xargs -r rm -f || true
}

if [ "$DO_BACKUP" = "1" ]; then
  if [ -n "$(env_value APP_DATABASE_URL)" ]; then
    echo "==> Бэкап БД: пропуск (используется внешняя БД из APP_DATABASE_URL)"
  else
    backup_sqlite
  fi
fi

# --- Сборка и запуск ----------------------------------------------------------
echo "==> Сборка образа (первый раз ~1-2 мин: установка зависимостей)"
if [ "$DO_BUILD" = "1" ]; then
  docker compose build
fi

echo "==> Запуск контейнеров (entrypoint применит миграции Alembic)"
docker compose up -d --remove-orphans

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
  if [ -n "$BEFORE_REV" ] && [ "$BEFORE_REV" != "$(git rev-parse --short HEAD 2>/dev/null || true)" ]; then
    echo "Для отката кода: git reset --hard ${BEFORE_REV} && ./scripts/deploy.sh --no-pull" >&2
  fi
  exit 1
fi

echo
echo "Готово: http://localhost:${APP_PORT}"
if [ -n "$BEFORE_REV" ]; then
  echo "Версия: $(git rev-parse --short HEAD 2>/dev/null || echo '—') (было: ${BEFORE_REV})"
fi
echo "Проверьте готовность OCR в индикаторе окружения (кнопка «Проверить провайдеров»)."
echo "Полезное:"
echo "  docker compose ps                 # статус"
echo "  docker compose logs -f app        # логи приложения"
echo "  ./scripts/deploy.sh --down        # остановить (данные сохраняются)"
