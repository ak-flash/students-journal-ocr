"""Проверка готовности окружения: БД, файловое хранилище, OCR-провайдеры и модели.

Используется в ``GET /api/status`` и в индикаторе готовности в веб-интерфейсе,
чтобы было видно, можно ли начинать работу (ключ, доступность провайдеров,
наличие моделей, квота бесплатных запросов OpenRouter).
"""
from __future__ import annotations

import logging
import tempfile
import threading
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.config import Settings, get_settings
from app.db.session import ensure_sqlite_dir, make_engine
from app.ocr.providers import (
    ProviderGroup,
    group_providers,
    openai_providers,
    provider_config_warnings,
    provider_labels,
)

logger = logging.getLogger(__name__)

# Переиспользуемые engine для проверки БД в /api/status (опрос каждые 4 с).
_STATUS_ENGINES: dict[str, Engine] = {}
_STATUS_ENGINES_LOCK = threading.Lock()


def _status_engine(url: str) -> Engine:
    with _STATUS_ENGINES_LOCK:
        engine = _STATUS_ENGINES.get(url)
        if engine is None:
            ensure_sqlite_dir(url)
            engine = make_engine(url)
            _STATUS_ENGINES[url] = engine
        return engine

CHECK_OK = "ok"
CHECK_WARN = "warn"
CHECK_PENDING = "pending"
CHECK_ERROR = "error"

OVERALL_READY = "ready"
OVERALL_DEGRADED = "degraded"
OVERALL_PENDING = "pending"
OVERALL_ERROR = "error"


def _check(check_id: str, title: str, status: str, detail: str, *, hint: str = "") -> dict[str, str]:
    return {"id": check_id, "title": title, "status": status, "detail": detail, "hint": hint}


# --------------------------------------------------------------------------- #
# Отдельные проверки
# --------------------------------------------------------------------------- #

def _check_database(settings: Settings) -> dict[str, str]:
    url = settings.database_url
    try:
        engine = _status_engine(url)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001 - любую ошибку показываем в статусе
        return _check(
            "database",
            "База данных",
            CHECK_ERROR,
            f"Нет соединения: {exc.__class__.__name__}: {str(exc)[:160]}",
            hint="Проверьте DATABASE_URL и доступность сервера БД.",
        )

    if url.startswith("sqlite"):
        raw = url.split("sqlite:///", 1)[-1].split("?", 1)[0]
        if not raw or raw == ":memory:":
            detail = "SQLite (в памяти)"
        else:
            detail = f"SQLite · {raw}"
    else:
        detail = f"{engine.dialect.name} · {engine.url.host or ''}/{engine.url.database or ''}".strip(" ·/")
    return _check("database", "База данных", CHECK_OK, detail)


def _check_storage(settings: Settings) -> dict[str, str]:
    paths = [settings.upload_path, settings.cell_path]
    try:
        for path in paths:
            path.mkdir(parents=True, exist_ok=True)
            # Временный файл проверяет запись в каталог и не оставляет следов
            # (на Windows удаляется ОС при закрытии, без явного unlink).
            with tempfile.TemporaryFile(dir=path) as probe:
                probe.write(b"ok")
    except OSError as exc:
        return _check(
            "storage",
            "Хранилище файлов",
            CHECK_ERROR,
            f"Каталог недоступен для записи: {exc}",
            hint="Проверьте права на UPLOAD_DIR и CELL_DIR.",
        )
    return _check(
        "storage",
        "Хранилище файлов",
        CHECK_OK,
        f"{settings.upload_path} · {settings.cell_path}",
    )


def _fetch_provider_models(
    base_url: str,
    api_key: str,
    transport: httpx.BaseTransport | None,
    timeout: float,
) -> tuple[list[dict[str, Any]] | None, tuple[str, object] | None]:
    """GET {base}/models -> (записи моделей провайдера, ошибка ("http", код) | ("net", имя))."""
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        with httpx.Client(timeout=timeout, transport=transport) as client:
            resp = client.get(f"{base_url}/models", headers=headers)
            resp.raise_for_status()
            data = resp.json()
    except httpx.HTTPStatusError as exc:
        return None, ("http", exc.response.status_code)
    except (httpx.HTTPError, ValueError) as exc:
        return None, ("net", exc.__class__.__name__)
    items: list[dict[str, Any]] = []
    if isinstance(data, dict):
        for item in data.get("data") or []:
            if isinstance(item, dict) and item.get("id"):
                items.append(item)
    return items, None


def _fetch_openrouter_key(
    base_url: str,
    api_key: str,
    transport: httpx.BaseTransport | None,
    timeout: float,
) -> tuple[dict[str, Any] | None, tuple[str, object] | None]:
    """GET {base}/key у OpenRouter: проверка ключа и остаток лимитов.

    ``/models`` у OpenRouter публичный, поэтому без этого запроса неверный ключ
    не был бы замечен до первого распознавания.
    """
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        with httpx.Client(timeout=timeout, transport=transport) as client:
            resp = client.get(f"{base_url}/key", headers=headers)
            resp.raise_for_status()
            data = resp.json()
    except httpx.HTTPStatusError as exc:
        return None, ("http", exc.response.status_code)
    except (httpx.HTTPError, ValueError) as exc:
        return None, ("net", exc.__class__.__name__)
    info = data.get("data") if isinstance(data, dict) else None
    return (info if isinstance(info, dict) else {}), None


def _is_openrouter(base_url: str) -> bool:
    try:
        host = (urlparse(base_url).netloc or "").lower()
    except ValueError:  # pragma: no cover
        host = ""
    return host == "openrouter.ai" or host.endswith(".openrouter.ai")


def _model_metadata_issue(meta: dict[str, Any]) -> tuple[str | None, str]:
    """Проверить метаданные модели из /models: принимает ли изображения и JSON-режим."""
    arch = meta.get("architecture")
    if isinstance(arch, dict):
        mods = arch.get("input_modalities")
        if isinstance(mods, list) and mods and "image" not in mods:
            return (
                "no_vision",
                "модель не принимает изображения (только текст) — распознавание фото невозможно",
            )
    params = meta.get("supported_parameters")
    if isinstance(params, list) and not any(
        p in params for p in ("response_format", "structured_outputs")
    ):
        return "no_json", "JSON-режим не заявлен (сработает fallback без response_format)"
    return None, ""


def _endpoint_checks(
    group: ProviderGroup,
    *,
    index: int,
    transport: httpx.BaseTransport | None,
    timeout: float,
) -> list[dict[str, str]]:
    """Две проверки на эндпоинт: доступность API (ocr[_2]) и наличие моделей (ocr_model[_2])."""
    suffix = "" if index == 0 else f"_{index + 1}"
    n = index + 1
    title = "OCR-движок (OpenAI-совместимый API)" if index == 0 else f"OCR-движок №{n} (OpenAI-совместимый API)"
    model_title = "Модель OCR" if index == 0 else f"Модель OCR №{n}"
    # Сбой основного провайдера — ошибка (распознавать нечем); сбой второго — предупреждение:
    # распознавание идёт основной моделью, но без сверки.
    fail_status = CHECK_ERROR if index == 0 else CHECK_WARN
    pending_status = CHECK_PENDING if index == 0 else CHECK_WARN
    base = group.base_url
    models = group.models
    model_label = " + ".join(models)
    env_url = "OPENAI_BASE_URL" if index == 0 else "OPENAI_2_BASE_URL"
    env_key = "OPENAI_API_KEY" if index == 0 else "OPENAI_2_API_KEY"

    catalog, err = _fetch_provider_models(base, group.api_key, transport, timeout)
    if err is not None:
        kind, info = err
        if kind == "http":
            code = int(info)  # type: ignore[arg-type]
            hint = f"Проверьте {env_url} (обычно заканчивается на /v1)."
            if code in (401, 403):
                hint = f"Проверьте {env_key}: провайдер отклонил ключ."
            detail = f"Провайдер {base} ответил HTTP {code}"
        else:
            hint = (
                "Проверьте OPENAI_BASE_URL и доступность сети."
                if index == 0
                else "Проверьте OPENAI_2_BASE_URL и доступность сети; без второго провайдера "
                     "распознавание пойдёт только основной моделью (без сверки)."
            )
            detail = f"Сервер недоступен: {base} ({info})"
        return [
            _check(f"ocr{suffix}", title, fail_status, detail, hint=hint),
            _check(
                f"ocr_model{suffix}", model_title, pending_status,
                f"{model_label}: статус неизвестен — провайдер недоступен",
            ),
        ]

    names = [str(item["id"]) for item in (catalog or [])]
    meta_by_id = {str(item["id"]): item for item in (catalog or [])}

    key_note = "ключ задан" if group.api_key else "без ключа"
    detail_parts = [base, key_note]
    server_status = CHECK_OK
    server_hint = ""
    if _is_openrouter(base):
        # У OpenRouter /models публичный: реальную проверку ключа и квоты делаем через /key.
        key_info, kerr = _fetch_openrouter_key(base, group.api_key, transport, timeout)
        if kerr is not None:
            kind, kinfo = kerr
            if kind == "http" and int(kinfo) in (401, 403):
                return [
                    _check(
                        f"ocr{suffix}", title, fail_status,
                        f"Провайдер {base} отклонил ключ (HTTP {int(kinfo)})",
                        hint=f"Проверьте {env_key}.",
                    ),
                    _check(
                        f"ocr_model{suffix}", model_title, pending_status,
                        f"{model_label}: статус неизвестен — ключ не принят",
                    ),
                ]
        elif key_info is not None:
            quota = key_info.get("free_model_daily_requests")
            if isinstance(quota, dict) and quota.get("limit") is not None and quota.get("remaining") is not None:
                remaining = int(quota["remaining"])
                limit = int(quota["limit"])
                used = int(quota.get("used") or 0)
                detail_parts.append(f"бесплатные запросы: осталось {remaining} из {limit}")
                if remaining <= 0 and any(m.endswith(":free") for m in models):
                    server_status = fail_status
                    detail_parts[-1] = (
                        f"дневной лимит бесплатных запросов исчерпан ({used}/{limit})"
                    )
                    server_hint = (
                        "Дневной лимит бесплатных запросов сбрасывается в 00:00 UTC. "
                        "Подождите, используйте платную модель или другого провайдера."
                    )
    server_ok = _check(
        f"ocr{suffix}", title, server_status, " · ".join(detail_parts), hint=server_hint
    )
    if not names:
        detail = f"{model_label} (список моделей провайдера не вернул)"
        model_check = _check(f"ocr_model{suffix}", model_title, CHECK_OK, detail)
    else:
        missing = [m for m in models if m not in names]
        if not missing:
            detail = model_label + (" · сверка двух моделей" if len(models) > 1 else "")
            status = CHECK_OK
            hint = ""
            bad_vision: list[str] = []
            no_json: list[str] = []
            for m in models:
                issue, _text = _model_metadata_issue(meta_by_id.get(m) or {})
                if issue == "no_vision":
                    bad_vision.append(m)
                elif issue == "no_json":
                    no_json.append(m)
            if bad_vision:
                status = CHECK_ERROR if index == 0 else CHECK_WARN
                detail = (
                    f"{', '.join(bad_vision)}: модель не принимает изображения (только текст) — "
                    f"распознавание фото невозможно"
                )
                hint = (
                    "Выберите модель с поддержкой изображений, например "
                    "google/gemma-4-31b-it:free или nvidia/nemotron-3.5-super-vl:free."
                )
            elif no_json:
                detail += " · JSON-режим не заявлен (сработает fallback без response_format)"
            model_check = _check(
                f"ocr_model{suffix}", model_title, status, detail, hint=hint
            )
        else:
            shown = ", ".join(names[:6]) + ("…" if len(names) > 6 else "")
            env_model = "OPENAI_MODEL / OPENAI_2_MODEL" if index == 0 else "OPENAI_2_MODEL"
            model_check = _check(
                f"ocr_model{suffix}",
                model_title,
                CHECK_WARN,
                f"{', '.join(missing)} не найдена в списке моделей провайдера",
                hint=f"Проверьте {env_model}. Провайдер отдаёт, например: {shown}",
            )
    return [server_ok, model_check]


def _check_openai(
    settings: Settings,
    *,
    transport: httpx.BaseTransport | None = None,
    timeout: float = 5.0,
) -> list[dict[str, str]]:
    """Проверка OpenAI-совместимых провайдеров: основного и (если задан) второго."""
    providers = openai_providers(settings)
    groups = group_providers(providers)
    checks: list[dict[str, str]] = []
    for index, group in enumerate(groups):
        checks.extend(_endpoint_checks(group, index=index, transport=transport, timeout=timeout))
    return checks


def _check_ocr(
    settings: Settings,
    *,
    transport: httpx.BaseTransport | None = None,
) -> list[dict[str, str]]:
    backend = (settings.ocr_backend or "").strip().lower()
    if backend == "stub":
        return [
            _check(
                "ocr",
                "OCR-движок",
                CHECK_WARN,
                "OCR-заглушка (stub): фото не распознаются, доступны демо-эталон и ручной разбор",
                hint="Для распознавания фото: OCR_BACKEND=openai и заполните OPENAI_BASE_URL / "
                     "OPENAI_API_KEY / OPENAI_MODEL (кнопка «Проверить провайдеров» — в индикаторе).",
            )
        ]
    if backend in ("openai", "openai_compatible", "openai-compatible", "compatible"):
        return _check_openai(settings, transport=transport)
    return [
        _check(
            "ocr",
            "OCR-движок",
            CHECK_ERROR,
            f"Неизвестный OCR_BACKEND: «{settings.ocr_backend}»",
            hint="Допустимые значения: openai (stub — только для тестов/демо).",
        )
    ]


# --------------------------------------------------------------------------- #
# Сборка общего статуса
# --------------------------------------------------------------------------- #

def _overall(checks: list[dict[str, str]]) -> str:
    statuses = {c["status"] for c in checks}
    if CHECK_ERROR in statuses:
        return OVERALL_ERROR
    if CHECK_PENDING in statuses:
        return OVERALL_PENDING
    if CHECK_WARN in statuses:
        return OVERALL_DEGRADED
    return OVERALL_READY


def _summary(overall: str, checks: list[dict[str, str]]) -> str:
    if overall == OVERALL_READY:
        return "Окружение готово — можно начинать работу"
    if overall == OVERALL_DEGRADED:
        warn = next(c for c in checks if c["status"] == CHECK_WARN)
        return f"Окружение готово частично: {warn['detail']}"
    if overall == OVERALL_PENDING:
        pend = next(c for c in checks if c["status"] == CHECK_PENDING)
        return f"Окружение готовится: {pend['detail']}"
    err = next(c for c in checks if c["status"] == CHECK_ERROR)
    return f"Окружение не готово: {err['detail']}"


def collect_environment_status(
    settings: Settings | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Вернуть снимок готовности окружения для UI/мониторинга."""
    settings = settings or get_settings()
    config_warnings = provider_config_warnings(settings)
    for warning in config_warnings:
        logger.warning("%s", warning)
    checks: list[dict[str, str]] = [
        _check_database(settings),
        _check_storage(settings),
        *_check_ocr(settings, transport=transport),
    ]
    if config_warnings:
        checks.append(_check(
            "ocr_config",
            "Настройки OCR",
            CHECK_WARN,
            "; ".join(config_warnings),
            hint="Исправьте значения переменных окружения (см. .env.example).",
        ))
    overall = _overall(checks)
    backend = (settings.ocr_backend or "").strip().lower()
    models: list[str] = []
    providers_info: list[dict[str, str]] = []
    if backend in ("openai", "openai_compatible", "openai-compatible", "compatible"):
        providers = openai_providers(settings)
        labels = provider_labels(providers)
        models = labels
        providers_info = [
            {"name": p.name, "base_url": p.base_url, "model": p.model, "label": label}
            for p, label in zip(providers, labels)
        ]
    return {
        "status": overall,
        "ready": overall in (OVERALL_READY, OVERALL_DEGRADED),
        "summary": _summary(overall, checks),
        "ocr_backend": backend,
        "model": models[0] if models else None,
        "models": models,
        "providers": providers_info,
        "config_warnings": config_warnings,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "checks": checks,
    }
