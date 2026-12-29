"""Проверка готовности окружения (GET /api/status и индикатор в UI)."""
from __future__ import annotations

import httpx

from app.config import Settings
from app.environment import (
    CHECK_ERROR,
    CHECK_OK,
    CHECK_PENDING,
    CHECK_WARN,
    OVERALL_DEGRADED,
    OVERALL_ERROR,
    OVERALL_PENDING,
    OVERALL_READY,
    collect_environment_status,
)


def _settings(tmp_path, **overrides) -> Settings:
    base = dict(
        ocr_backend="stub",
        upload_dir=tmp_path / "uploads",
        cell_dir=tmp_path / "cells",
        database_url=f"sqlite:///{(tmp_path / 'status.sqlite3').as_posix()}",
    )
    base.update(overrides)
    # Не читаем локальный .env: тесты должны быть изолированы от настроек разработчика.
    return Settings(_env_file=None, **base)


def _by_id(status: dict) -> dict[str, dict]:
    return {c["id"]: c for c in status["checks"]}


def test_stub_backend_is_degraded_but_ready(tmp_path):
    status = collect_environment_status(_settings(tmp_path))
    assert status["status"] == OVERALL_DEGRADED
    assert status["ready"] is True
    assert status["ocr_backend"] == "stub"
    checks = _by_id(status)
    assert checks["database"]["status"] == CHECK_OK
    assert "SQLite" in checks["database"]["detail"]
    assert checks["storage"]["status"] == CHECK_OK
    assert checks["ocr"]["status"] == CHECK_WARN
    assert "stub" in status["summary"]


def test_unknown_backend_is_error(tmp_path):
    status = collect_environment_status(_settings(tmp_path, ocr_backend="magic"))
    assert status["status"] == OVERALL_ERROR
    assert "magic" in _by_id(status)["ocr"]["detail"]


def _models_transport(ids: list[str], *, status_code: int = 200) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/models"
        if status_code >= 400:
            return httpx.Response(status_code, json={"error": {"message": "denied"}})
        return httpx.Response(200, json={"data": [{"id": i} for i in ids]})

    return httpx.MockTransport(handler)


def test_openai_backend_ready(tmp_path):
    status = collect_environment_status(
        _settings(tmp_path, ocr_backend="openai", openai_model="gpt-4o-mini", openai_api_key="sk-test"),
        transport=_models_transport(["gpt-4o-mini", "gpt-4o"]),
    )
    assert status["status"] == OVERALL_READY
    assert status["ready"] is True
    assert status["ocr_backend"] == "openai"
    assert status["model"] == "gpt-4o-mini"
    assert status["models"] == ["gpt-4o-mini"]
    checks = _by_id(status)
    assert checks["ocr"]["status"] == CHECK_OK
    assert "ключ задан" in checks["ocr"]["detail"]
    assert checks["ocr_model"]["status"] == CHECK_OK
    assert "anonymize" not in checks


def test_openai_backend_model_not_in_list_is_warning(tmp_path):
    status = collect_environment_status(
        _settings(tmp_path, ocr_backend="openai", openai_model="my-model"),
        transport=_models_transport(["gpt-4o-mini"]),
    )
    assert status["status"] == OVERALL_DEGRADED
    assert status["ready"] is True
    checks = _by_id(status)
    assert checks["ocr"]["status"] == CHECK_OK
    assert checks["ocr_model"]["status"] == CHECK_WARN
    assert "gpt-4o-mini" in checks["ocr_model"]["hint"]


def test_openai_backend_empty_model_list_still_ready(tmp_path):
    status = collect_environment_status(
        _settings(tmp_path, ocr_backend="openai", openai_model="my-model"),
        transport=_models_transport([]),
    )
    assert status["status"] == OVERALL_READY
    checks = _by_id(status)
    assert checks["ocr_model"]["status"] == CHECK_OK
    assert "список моделей" in checks["ocr_model"]["detail"]


def test_openai_backend_auth_error(tmp_path):
    status = collect_environment_status(
        _settings(tmp_path, ocr_backend="openai", openai_api_key="bad"),
        transport=_models_transport([], status_code=401),
    )
    assert status["status"] == OVERALL_ERROR
    assert status["ready"] is False
    checks = _by_id(status)
    assert checks["ocr"]["status"] == CHECK_ERROR
    assert "401" in checks["ocr"]["detail"]
    assert "OPENAI_API_KEY" in checks["ocr"]["hint"]
    assert checks["ocr_model"]["status"] == CHECK_PENDING


def test_openai_two_models_ready(tmp_path):
    status = collect_environment_status(
        _settings(
            tmp_path, ocr_backend="openai", openai_model="gpt-4o-mini",
            openai_model_2="gpt-4o", openai_api_key="sk-test",
        ),
        transport=_models_transport(["gpt-4o-mini", "gpt-4o", "gpt-3.5-turbo"]),
    )
    assert status["status"] == OVERALL_READY
    assert status["ready"] is True
    assert status["model"] == "gpt-4o-mini"
    assert status["models"] == ["gpt-4o-mini", "gpt-4o"]
    checks = _by_id(status)
    assert checks["ocr_model"]["status"] == CHECK_OK
    assert "gpt-4o-mini + gpt-4o" in checks["ocr_model"]["detail"]
    assert "сверка двух моделей" in checks["ocr_model"]["detail"]


def test_openai_second_model_missing_warns(tmp_path):
    status = collect_environment_status(
        _settings(
            tmp_path, ocr_backend="openai", openai_model="gpt-4o-mini",
            openai_model_2="no-such-model",
        ),
        transport=_models_transport(["gpt-4o-mini", "gpt-4o"]),
    )
    assert status["status"] == OVERALL_DEGRADED
    assert status["ready"] is True
    checks = _by_id(status)
    assert checks["ocr_model"]["status"] == CHECK_WARN
    assert "no-such-model" in checks["ocr_model"]["detail"]
    assert "gpt-4o-mini" not in checks["ocr_model"]["detail"]
    assert "OPENAI_2_MODEL" in checks["ocr_model"]["hint"]


def test_openai_same_model_twice_listed_once(tmp_path):
    status = collect_environment_status(
        _settings(tmp_path, ocr_backend="openai", openai_model="gpt-4o-mini", openai_model_2="gpt-4o-mini"),
        transport=_models_transport(["gpt-4o-mini"]),
    )
    assert status["models"] == ["gpt-4o-mini"]
    assert _by_id(status)["ocr_model"]["status"] == CHECK_OK
    assert "сверка" not in _by_id(status)["ocr_model"]["detail"]


def test_openai_error_pending_mentions_both_models(tmp_path):
    status = collect_environment_status(
        _settings(
            tmp_path, ocr_backend="openai", openai_model="gpt-4o-mini",
            openai_model_2="gpt-4o", openai_api_key="bad",
        ),
        transport=_models_transport([], status_code=401),
    )
    checks = _by_id(status)
    assert "gpt-4o-mini + gpt-4o" in checks["ocr_model"]["detail"]


def _providers_transport(routes: dict[str, tuple[int, list[str]]]) -> httpx.MockTransport:
    """Мок провайдеров по хосту: {host: (код, [id моделей])}."""
    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host not in routes:
            return httpx.Response(404, json={"error": {"message": "unknown host"}})
        code, ids = routes[host]
        if code >= 400:
            return httpx.Response(code, json={"error": {"message": "denied"}})
        assert request.url.path == "/v1/models"
        return httpx.Response(200, json={"data": [{"id": i} for i in ids]})

    return httpx.MockTransport(handler)


def _two_provider_settings(tmp_path, **overrides) -> Settings:
    base = dict(
        ocr_backend="openai",
        openai_base_url="https://api.test/v1",
        openai_api_key="sk-1",
        openai_model="gpt-4o-mini",
        openai_2_base_url="https://other.test/v1",
        openai_2_api_key="sk-2",
        openai_2_model="google/gemini-flash",
    )
    base.update(overrides)
    return _settings(tmp_path, **base)


def test_openai_two_different_providers_ready(tmp_path):
    status = collect_environment_status(
        _two_provider_settings(tmp_path),
        transport=_providers_transport({
            "api.test": (200, ["gpt-4o-mini", "gpt-4o"]),
            "other.test": (200, ["google/gemini-flash"]),
        }),
    )
    assert status["status"] == OVERALL_READY
    assert status["ready"] is True
    assert status["models"] == ["gpt-4o-mini", "google/gemini-flash"]
    assert [p["base_url"] for p in status["providers"]] == [
        "https://api.test/v1", "https://other.test/v1",
    ]
    assert [p["name"] for p in status["providers"]] == ["openai", "openai_2"]
    checks = _by_id(status)
    assert checks["ocr"]["status"] == CHECK_OK
    assert checks["ocr_model"]["status"] == CHECK_OK
    assert checks["ocr_model"]["detail"] == "gpt-4o-mini"
    assert checks["ocr_2"]["status"] == CHECK_OK
    assert "https://other.test/v1" in checks["ocr_2"]["detail"]
    assert "ключ задан" in checks["ocr_2"]["detail"]
    assert checks["ocr_model_2"]["status"] == CHECK_OK
    assert checks["ocr_model_2"]["detail"] == "google/gemini-flash"


def test_openai_second_provider_unreachable_is_warning(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.test":
            return httpx.Response(200, json={"data": [{"id": "gpt-4o-mini"}]})
        raise httpx.ConnectError("connection refused", request=request)

    status = collect_environment_status(
        _two_provider_settings(tmp_path),
        transport=httpx.MockTransport(handler),
    )
    assert status["status"] == OVERALL_DEGRADED
    assert status["ready"] is True
    assert "частично" in status["summary"]
    checks = _by_id(status)
    assert checks["ocr"]["status"] == CHECK_OK
    assert checks["ocr_model"]["status"] == CHECK_OK
    assert checks["ocr_2"]["status"] == CHECK_WARN
    assert "https://other.test/v1" in checks["ocr_2"]["detail"]
    assert "OPENAI_2_BASE_URL" in checks["ocr_2"]["hint"]
    assert checks["ocr_model_2"]["status"] == CHECK_WARN
    assert "статус неизвестен" in checks["ocr_model_2"]["detail"]


def test_openai_second_provider_auth_error_warns(tmp_path):
    status = collect_environment_status(
        _two_provider_settings(tmp_path),
        transport=_providers_transport({
            "api.test": (200, ["gpt-4o-mini"]),
            "other.test": (401, []),
        }),
    )
    assert status["status"] == OVERALL_DEGRADED
    assert status["ready"] is True
    checks = _by_id(status)
    assert checks["ocr_2"]["status"] == CHECK_WARN
    assert "401" in checks["ocr_2"]["detail"]
    assert "OPENAI_2_API_KEY" in checks["ocr_2"]["hint"]


def test_openai_second_provider_model_missing_warns(tmp_path):
    status = collect_environment_status(
        _two_provider_settings(tmp_path, openai_2_model="no-such-model"),
        transport=_providers_transport({
            "api.test": (200, ["gpt-4o-mini"]),
            "other.test": (200, ["google/gemini-flash", "openai/gpt-4o"]),
        }),
    )
    assert status["status"] == OVERALL_DEGRADED
    assert status["ready"] is True
    checks = _by_id(status)
    assert checks["ocr_2"]["status"] == CHECK_OK
    assert checks["ocr_model_2"]["status"] == CHECK_WARN
    assert "no-such-model" in checks["ocr_model_2"]["detail"]
    assert "OPENAI_2_MODEL" in checks["ocr_model_2"]["hint"]
    assert "google/gemini-flash" in checks["ocr_model_2"]["hint"]


def test_openai_second_provider_empty_model_list_still_ok(tmp_path):
    status = collect_environment_status(
        _two_provider_settings(tmp_path),
        transport=_providers_transport({
            "api.test": (200, ["gpt-4o-mini"]),
            "other.test": (200, []),
        }),
    )
    assert status["status"] == OVERALL_READY
    checks = _by_id(status)
    assert checks["ocr_model_2"]["status"] == CHECK_OK
    assert "список моделей" in checks["ocr_model_2"]["detail"]


def test_openai_same_model_on_two_providers_disambiguated(tmp_path):
    status = collect_environment_status(
        _two_provider_settings(tmp_path, openai_2_model="gpt-4o-mini"),
        transport=_providers_transport({
            "api.test": (200, ["gpt-4o-mini"]),
            "other.test": (200, ["gpt-4o-mini"]),
        }),
    )
    assert status["status"] == OVERALL_READY
    assert status["models"] == ["gpt-4o-mini · api.test", "gpt-4o-mini · other.test"]
    checks = _by_id(status)
    assert checks["ocr_model"]["detail"] == "gpt-4o-mini"
    assert checks["ocr_model_2"]["detail"] == "gpt-4o-mini"


def test_openai_compatible_alias_backend(tmp_path):
    status = collect_environment_status(
        _settings(tmp_path, ocr_backend="openai-compatible", openai_model="gpt-4o-mini"),
        transport=_models_transport(["gpt-4o-mini"]),
    )
    assert status["status"] == OVERALL_READY
    assert status["model"] == "gpt-4o-mini"


def test_database_error_reported(tmp_path):
    # Каталог вместо файла БД -> SQLite не сможет открыть базу
    bad = tmp_path / "as_dir.sqlite3"
    bad.mkdir()
    status = collect_environment_status(
        _settings(tmp_path, database_url=f"sqlite:///{bad.as_posix()}")
    )
    assert status["status"] == OVERALL_ERROR
    assert _by_id(status)["database"]["status"] == CHECK_ERROR


def test_storage_error_reported(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("not a dir", encoding="utf-8")
    status = collect_environment_status(
        _settings(tmp_path, upload_dir=blocker / "uploads")
    )
    assert status["status"] == OVERALL_ERROR
    assert _by_id(status)["storage"]["status"] == CHECK_ERROR


def test_api_status_endpoint(client):
    r = client.get("/api/status")
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == OVERALL_DEGRADED  # в тестах OCR_BACKEND=stub
    assert data["ready"] is True
    assert {c["id"] for c in data["checks"]} >= {"database", "storage", "ocr"}
    assert data["checked_at"]


# --------------------------------------------------------------------------- #
# OpenRouter: проверка ключа через /key, квота бесплатных моделей, метаданные модели
# --------------------------------------------------------------------------- #

def _openrouter_settings(tmp_path, **overrides):
    base = dict(
        ocr_backend="openai",
        openai_base_url="https://openrouter.ai/api/v1",
        openai_api_key="sk-or-test",
        openai_model="google/gemma-4-31b-it:free",
    )
    base.update(overrides)
    return _settings(tmp_path, **base)


def _openrouter_handler(
    models: list[dict],
    *,
    key_info: dict | None = None,
    key_status: int = 200,
    primary_models: list[str] | None = None,
):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.test":
            return httpx.Response(200, json={"data": [{"id": i} for i in (primary_models or ["gpt-4o-mini"])]})
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": models})
        if request.url.path.endswith("/key"):
            if key_status >= 400:
                return httpx.Response(key_status, json={"error": {"message": "denied"}})
            return httpx.Response(200, json={"data": key_info or {}})
        return httpx.Response(404)

    return httpx.MockTransport(handler)


GEMMA_MODEL = {
    "id": "google/gemma-4-31b-it:free",
    "architecture": {"input_modalities": ["image", "text", "video"], "output_modalities": ["text"]},
    "supported_parameters": ["max_tokens", "response_format", "temperature"],
}


def test_openrouter_key_checked_and_quota_reported(tmp_path):
    status = collect_environment_status(
        _openrouter_settings(tmp_path),
        transport=_openrouter_handler(
            [GEMMA_MODEL],
            key_info={"limit": 1, "usage": 0, "free_model_daily_requests": {"used": 10, "limit": 1000, "remaining": 990}},
        ),
    )
    assert status["status"] == OVERALL_READY
    checks = _by_id(status)
    assert checks["ocr"]["status"] == CHECK_OK
    assert "ключ задан" in checks["ocr"]["detail"]
    assert "осталось 990 из 1000" in checks["ocr"]["detail"]
    assert checks["ocr_model"]["status"] == CHECK_OK
    assert checks["ocr_model"]["detail"] == "google/gemma-4-31b-it:free"


def test_openrouter_bad_key_is_error(tmp_path):
    status = collect_environment_status(
        _openrouter_settings(tmp_path),
        transport=_openrouter_handler([GEMMA_MODEL], key_status=401),
    )
    assert status["status"] == OVERALL_ERROR
    checks = _by_id(status)
    assert checks["ocr"]["status"] == CHECK_ERROR
    assert "отклонил ключ" in checks["ocr"]["detail"]
    assert "OPENAI_API_KEY" in checks["ocr"]["hint"]
    assert checks["ocr_model"]["status"] == CHECK_PENDING


def test_openrouter_free_quota_exhausted(tmp_path):
    status = collect_environment_status(
        _openrouter_settings(tmp_path),
        transport=_openrouter_handler(
            [GEMMA_MODEL],
            key_info={"limit": 1, "usage": 0, "free_model_daily_requests": {"used": 1000, "limit": 1000, "remaining": 0}},
        ),
    )
    assert status["status"] == OVERALL_ERROR
    checks = _by_id(status)
    assert checks["ocr"]["status"] == CHECK_ERROR
    assert "исчерпан (1000/1000)" in checks["ocr"]["detail"]
    assert "00:00 UTC" in checks["ocr"]["hint"]


def test_openrouter_second_provider_bad_key_is_warning(tmp_path):
    status = collect_environment_status(
        _two_provider_settings(
            tmp_path,
            openai_2_base_url="https://openrouter.ai/api/v1",
            openai_2_model="google/gemma-4-31b-it:free",
        ),
        transport=_openrouter_handler([GEMMA_MODEL], key_status=401),
    )
    assert status["status"] == OVERALL_DEGRADED
    assert status["ready"] is True
    checks = _by_id(status)
    assert checks["ocr"]["status"] == CHECK_OK
    assert checks["ocr_2"]["status"] == CHECK_WARN
    assert "отклонил ключ" in checks["ocr_2"]["detail"]
    assert "OPENAI_2_API_KEY" in checks["ocr_2"]["hint"]


def test_model_without_vision_is_error(tmp_path):
    text_only = {
        "id": "google/gemma-4-31b-it:free",
        "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
        "supported_parameters": ["response_format"],
    }
    status = collect_environment_status(
        _openrouter_settings(tmp_path),
        transport=_openrouter_handler([text_only], key_info={"limit": 1, "usage": 0}),
    )
    assert status["status"] == OVERALL_ERROR
    checks = _by_id(status)
    assert checks["ocr_model"]["status"] == CHECK_ERROR
    assert "не принимает изображения" in checks["ocr_model"]["detail"]
    assert "gemma" in checks["ocr_model"]["hint"]


def test_second_provider_text_only_model_warns(tmp_path):
    text_only = {
        "id": "google/gemma-4-31b-it:free",
        "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
        "supported_parameters": ["response_format"],
    }
    status = collect_environment_status(
        _two_provider_settings(
            tmp_path,
            openai_2_base_url="https://openrouter.ai/api/v1",
            openai_2_model="google/gemma-4-31b-it:free",
        ),
        transport=_openrouter_handler([text_only], key_info={"limit": 1, "usage": 0}),
    )
    assert status["status"] == OVERALL_DEGRADED
    assert status["ready"] is True
    checks = _by_id(status)
    assert checks["ocr_model"]["status"] == CHECK_OK
    assert checks["ocr_model_2"]["status"] == CHECK_WARN
    assert "не принимает изображения" in checks["ocr_model_2"]["detail"]


def test_model_without_json_mode_noted(tmp_path):
    no_json = {
        "id": "google/gemma-4-31b-it:free",
        "architecture": {"input_modalities": ["image", "text"]},
        "supported_parameters": ["max_tokens", "temperature"],
    }
    status = collect_environment_status(
        _openrouter_settings(tmp_path),
        transport=_openrouter_handler([no_json], key_info={"limit": 1, "usage": 0}),
    )
    assert status["status"] == OVERALL_READY
    checks = _by_id(status)
    assert checks["ocr_model"]["status"] == CHECK_OK
    assert "JSON-режим не заявлен" in checks["ocr_model"]["detail"]
