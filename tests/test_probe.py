"""Тесты активной проверки провайдеров (POST /api/status/probe)."""
from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx

from app.config import Settings
from app.ocr.probe import probe_image_b64, probe_providers


def _settings(tmp_path: Path, **overrides) -> Settings:
    base = dict(
        ocr_backend="openai",
        openai_base_url="https://api.test/v1",
        openai_api_key="sk-test",
        openai_model="gpt-4o-mini",
        openai_model_2="",
        upload_dir=tmp_path / "uploads",
        cell_dir=tmp_path / "cells",
        database_url=f"sqlite:///{(tmp_path / 't.sqlite3').as_posix()}",
    )
    base.update(overrides)
    return Settings(_env_file=None, **base)


def _ok_transport(content: str = '{"digit": "5"}', *, seen: list | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": content}}]
        })

    return httpx.MockTransport(handler)


def test_probe_ok_sends_image_and_json(tmp_path):
    seen: list[httpx.Request] = []
    res = probe_providers(_settings(tmp_path), transport=_ok_transport(seen=seen))
    assert res["status"] == "ok"
    assert "корректно" in res["summary"]
    assert len(res["results"]) == 1
    r = res["results"][0]
    assert r["name"] == "openai"
    assert r["label"] == "gpt-4o-mini"
    assert r["status"] == "ok"
    assert r["http_status"] == 200
    assert isinstance(r["latency_ms"], int) and r["latency_ms"] >= 0
    assert r["json_fallback"] is False
    assert "цифра распознана" in r["detail"] and "JSON корректен" in r["detail"]

    assert len(seen) == 1
    req = seen[0]
    assert str(req.url) == "https://api.test/v1/chat/completions"
    assert req.headers["authorization"] == "Bearer sk-test"
    body = json.loads(req.content)
    assert body["model"] == "gpt-4o-mini"
    assert body["response_format"] == {"type": "json_object"}
    content = body["messages"][0]["content"]
    image_part = next(p for p in content if p["type"] == "image_url")
    assert image_part["image_url"]["detail"] == "high"
    url = image_part["image_url"]["url"]
    assert url.startswith("data:image/jpeg;base64,")
    assert len(base64.b64decode(url.split(",", 1)[1])) > 100


def test_probe_image_is_jpeg_with_digit(tmp_path):
    b64 = probe_image_b64()
    raw = base64.b64decode(b64)
    assert raw[:2] == b"\xff\xd8"  # JPEG SOI


def test_probe_wrong_digit_warns(tmp_path):
    res = probe_providers(_settings(tmp_path), transport=_ok_transport('{"digit": "3"}'))
    assert res["status"] == "warn"
    r = res["results"][0]
    assert r["status"] == "warn"
    assert "неверно" in r["detail"]
    assert "ошибаться" in r["hint"]


def test_probe_non_json_warns(tmp_path):
    res = probe_providers(_settings(tmp_path), transport=_ok_transport("Пять"))
    assert res["status"] == "warn"
    r = res["results"][0]
    assert r["status"] == "warn"
    assert "не в формате JSON" in r["detail"]


def test_probe_fenced_json_is_accepted(tmp_path):
    res = probe_providers(
        _settings(tmp_path),
        transport=_ok_transport('```json\n{"digit": "5"}\n```'),
    )
    assert res["status"] == "ok"


def test_probe_rate_limited_is_warning(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={"Retry-After": "30"},
            json={
                "error": {
                    "message": "Provider returned error",
                    "code": 429,
                    "metadata": {
                        "raw": "google/gemma-4-31b-it:free is temporarily rate-limited upstream",
                        "provider_name": "Google AI Studio",
                    },
                }
            },
        )

    res = probe_providers(
        _settings(tmp_path, openai_model="google/gemma-4-31b-it:free"),
        transport=httpx.MockTransport(handler),
    )
    assert res["status"] == "warn"
    r = res["results"][0]
    assert r["status"] == "warn"
    assert r["http_status"] == 429
    assert "rate-limited upstream" in r["detail"]
    assert "Retry-After: 30" in r["detail"]
    assert "Повторите позже" in r["hint"]


def test_probe_auth_error(tmp_path):
    transport = httpx.MockTransport(
        lambda request: httpx.Response(401, json={"error": {"message": "invalid api key"}})
    )
    res = probe_providers(_settings(tmp_path), transport=transport)
    assert res["status"] == "error"
    r = res["results"][0]
    assert r["status"] == "error" and r["http_status"] == 401
    assert "отклонил ключ" in r["detail"]
    assert "OPENAI_API_KEY" in r["hint"]


def test_probe_model_not_found(tmp_path):
    transport = httpx.MockTransport(
        lambda request: httpx.Response(404, json={"error": {"message": "model not found"}})
    )
    res = probe_providers(_settings(tmp_path), transport=transport)
    assert res["status"] == "error"
    r = res["results"][0]
    assert r["http_status"] == 404
    assert "недоступна" in r["detail"]
    assert "OPENAI_MODEL" in r["hint"]


def test_probe_network_error(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    res = probe_providers(_settings(tmp_path), transport=httpx.MockTransport(handler))
    assert res["status"] == "error"
    r = res["results"][0]
    assert r["status"] == "error"
    assert "недоступен" in r["detail"]
    assert "OPENAI_BASE_URL" in r["hint"]


def test_probe_timeout(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=request)

    res = probe_providers(_settings(tmp_path), transport=httpx.MockTransport(handler), timeout=7.0)
    assert res["status"] == "error"
    r = res["results"][0]
    assert "не ответил за 7 с" in r["detail"]


def test_probe_falls_back_without_json_mode(tmp_path):
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if "response_format" in body:
            return httpx.Response(400, json={"error": {"message": "response_format unsupported"}})
        return httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": '{"digit": "5"}'}}]
        })

    res = probe_providers(_settings(tmp_path), transport=httpx.MockTransport(handler))
    assert res["status"] == "ok"
    r = res["results"][0]
    assert r["status"] == "ok"
    assert r["json_fallback"] is True
    assert "fallback" in r["detail"]
    assert len(calls) == 2
    assert "response_format" in calls[0]
    assert "response_format" not in calls[1]
    image_part = next(p for p in calls[1]["messages"][0]["content"] if p["type"] == "image_url")
    assert "detail" not in image_part["image_url"]


def test_probe_sends_reasoning_effort(tmp_path):
    seen: list[httpx.Request] = []
    res = probe_providers(
        _settings(tmp_path, openai_reasoning_effort="none"),
        transport=_ok_transport(seen=seen),
    )
    assert res["status"] == "ok"
    body = json.loads(seen[0].content)
    assert body["reasoning_effort"] == "none"


def test_probe_falls_back_without_reasoning_effort(tmp_path):
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if "reasoning_effort" in body:
            return httpx.Response(400, json={"error": {"message": "reasoning_effort unsupported"}})
        return httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": '{"digit": "5"}'}}]
        })

    res = probe_providers(
        _settings(tmp_path, openai_reasoning_effort="none"),
        transport=httpx.MockTransport(handler),
    )
    assert res["status"] == "ok"
    assert res["results"][0]["json_fallback"] is True
    assert len(calls) == 2
    assert "reasoning_effort" in calls[0]
    assert "reasoning_effort" not in calls[1]


def test_probe_two_providers_one_rate_limited(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.test":
            return httpx.Response(200, json={
                "choices": [{"message": {"role": "assistant", "content": '{"digit": "5"}'}}]
            })
        return httpx.Response(429, json={"error": {"message": "upstream shared pool"}})

    settings = _settings(
        tmp_path,
        openai_2_base_url="https://other.test/v1",
        openai_2_api_key="sk-2",
        openai_2_model="google/gemma-4-31b-it:free",
    )
    res = probe_providers(settings, transport=httpx.MockTransport(handler))
    assert res["status"] == "warn"
    assert [r["name"] for r in res["results"]] == ["openai", "openai_2"]
    assert [r["status"] for r in res["results"]] == ["ok", "warn"]
    assert "google/gemma-4-31b-it:free" in res["summary"]


def test_probe_two_providers_all_ok(tmp_path):
    res = probe_providers(
        _settings(
            tmp_path,
            openai_2_base_url="https://other.test/v1",
            openai_2_api_key="sk-2",
            openai_2_model="gemma",
        ),
        transport=_ok_transport(),
    )
    assert res["status"] == "ok"
    assert [r["status"] for r in res["results"]] == ["ok", "ok"]
    assert [r["model"] for r in res["results"]] == ["gpt-4o-mini", "gemma"]


def test_probe_skipped_for_stub_without_keys(tmp_path):
    settings = _settings(tmp_path, ocr_backend="stub", openai_api_key="")
    res = probe_providers(settings, transport=_ok_transport())
    assert res["status"] == "skipped"
    assert res["results"] == []
    assert "OCR_BACKEND=stub" in res["summary"]


def test_probe_runs_for_stub_when_keys_configured(tmp_path):
    settings = _settings(tmp_path, ocr_backend="stub", openai_api_key="sk-test")
    res = probe_providers(settings, transport=_ok_transport())
    assert res["status"] == "ok"
    assert res["results"][0]["label"] == "gpt-4o-mini"


def test_probe_skipped_without_model(tmp_path):
    settings = _settings(tmp_path, openai_model="", openai_model_2="")
    res = probe_providers(settings, transport=_ok_transport())
    assert res["status"] == "skipped"
    assert "OPENAI_MODEL" in res["summary"]


def test_api_probe_endpoint_skipped_for_stub(client, monkeypatch):
    from app.config import get_settings

    # В локальном .env могут быть ключи — для теста «провайдеры не настроены» гасим их.
    for var in ("OPENAI_API_KEY", "OPENAI_2_API_KEY", "OPENAI_MODEL", "OPENAI_2_MODEL"):
        monkeypatch.setenv(var, "")
    get_settings.cache_clear()
    r = client.post("/api/status/probe")
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "skipped"
    assert data["results"] == []


def test_api_probe_endpoint_returns_result(client, monkeypatch):
    monkeypatch.setattr(
        "app.api.routes.probe_providers",
        lambda settings: {
            "status": "ok",
            "summary": "Все провайдеры ответили корректно",
            "checked_at": "2026-12-27T00:00:00+00:00",
            "results": [{"name": "openai", "label": "m", "status": "ok", "detail": "ok"}],
        },
    )
    r = client.post("/api/status/probe")
    assert r.status_code == 200
    assert r.json()["results"][0]["status"] == "ok"
