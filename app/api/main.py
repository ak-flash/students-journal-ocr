"""Точка входа FastAPI-приложения."""
from __future__ import annotations

import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from sqlalchemy import inspect as sa_inspect, text

from app.api.routes import router
from app.config import BASE_DIR, get_settings
from app.db import get_engine

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"


def init_db() -> None:
    """Проверить, что схема БД инициализирована через Alembic.

    Никаких ``Base.metadata.create_all`` при старте: на существующей БД без
    миграций это молча создавало бы расхождение схемы. Таблицы и версии
    применяются командой ``alembic upgrade head`` (в Docker — entrypoint).
    """
    engine = get_engine()
    inspector = sa_inspect(engine)
    tables = set(inspector.get_table_names())
    if not tables:
        logger.warning(
            "БД пуста: выполните 'alembic upgrade head' перед запуском приложения"
        )
        return
    if "alembic_version" not in tables:
        logger.warning(
            "В БД есть таблицы, но нет alembic_version: схема не управляется Alembic. "
            "Выполните 'alembic upgrade head' (или выполните миграцию вручную)"
        )
        return
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        cfg = Config(str(BASE_DIR / "alembic.ini"))
        cfg.set_main_option("script_location", str(BASE_DIR / "alembic"))
        heads = set(ScriptDirectory.from_config(cfg).get_heads())
        with engine.connect() as conn:
            current = {row[0] for row in conn.execute(text("SELECT version_num FROM alembic_version"))}
        if heads and current != heads:
            logger.warning(
                "Версия схемы БД (%s) не совпадает с head Alembic (%s): выполните 'alembic upgrade head'",
                ", ".join(sorted(current)) or "нет", ", ".join(sorted(heads)),
            )
    except Exception as exc:  # pragma: no cover - проверка не должна ронять старт
        logger.debug("Не удалось проверить версию Alembic: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        init_db()
    except Exception as exc:  # pragma: no cover - например, БД ещё не поднялась
        logger.warning("Не удалось инициализировать БД при старте: %s", exc)
    yield


SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=settings.app_title, version="0.1.0", lifespan=lifespan)

    @app.middleware("http")
    async def api_key_guard(request: Request, call_next):
        """Простая защита API-ключом для изменяющих запросов (если задан API_KEY).

        Ключ передаётся заголовком ``X-API-Key`` (или ``Authorization: Bearer``).
        Заголовок не отправляется браузером в межсайтовых формах автоматически,
        поэтому он также закрывает CSRF для изменяющих операций.
        """
        api_key = (settings.api_key or "").strip()
        if (
            api_key
            and request.url.path.startswith("/api/")
            and request.method not in SAFE_METHODS
        ):
            provided = (request.headers.get("x-api-key") or "").strip()
            if not provided:
                auth = (request.headers.get("authorization") or "").strip()
                if auth.lower().startswith("bearer "):
                    provided = auth[7:].strip()
            if not provided or not secrets.compare_digest(provided, api_key):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Требуется корректный API-ключ (X-API-Key)"},
                    headers={"WWW-Authenticate": "ApiKey"},
                )
        return await call_next(request)

    app.include_router(router)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        return templates.TemplateResponse(request, "index.html", {"title": settings.app_title})

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return HTMLResponse(status_code=204)

    return app


app = create_app()


def main() -> None:  # pragma: no cover - ручной запуск
    import uvicorn

    uvicorn.run("app.api.main:app", host="0.0.0.0", port=8000, reload=False)


if __name__ == "__main__":  # pragma: no cover
    main()
