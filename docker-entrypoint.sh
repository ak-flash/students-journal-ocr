#!/bin/sh
# Ожидание БД -> миграции Alembic -> запуск приложения.
set -e

echo "[entrypoint] DATABASE_URL=${DATABASE_URL:-<default from settings>}"

python - <<'PY'
import os
import sys
import time

from sqlalchemy import create_engine, text

from app.config import get_settings

url = get_settings().database_url
if url.startswith("sqlite"):
    print(f"[entrypoint] SQLite: {url} (ожидание БД не требуется)")
    sys.exit(0)

attempts = int(os.environ.get("DB_WAIT_ATTEMPTS", "60"))
delay = float(os.environ.get("DB_WAIT_DELAY", "2"))

engine = create_engine(url, pool_pre_ping=True)
last_error = None
for i in range(1, attempts + 1):
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        print(f"[entrypoint] БД доступна (попытка {i})")
        break
    except Exception as exc:  # noqa: BLE001
        last_error = exc
        print(f"[entrypoint] БД недоступна (попытка {i}/{attempts}): {exc}", file=sys.stderr)
        time.sleep(delay)
else:
    print(f"[entrypoint] Не удалось подключиться к БД: {last_error}", file=sys.stderr)
    sys.exit(1)
PY

echo "[entrypoint] Применяем миграции Alembic..."
alembic upgrade head

echo "[entrypoint] Запуск: $*"
exec "$@"
