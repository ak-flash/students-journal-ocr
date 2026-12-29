"""Активная проверка OpenAI-совместимых провайдеров («пробник»).

В отличие от ``GET /api/status`` (который только смотрит ``GET /models`` и наличие
модели в списке), здесь каждому настроенному провайдеру отправляется крошечное
синтетическое изображение с одной цифрой и просьбой ответить JSON. Так проверяются:
доступность эндпоинта, валидность ключа, доступ к модели, приём изображений,
поддержка JSON-режима (с fallback) и качество распознавания цифры.

Запрос платный/квотный (для бесплатных моделей расходует 1 запрос из дневного лимита),
поэтому запускается только по кнопке/запросу пользователя, а не в опросе статуса.
"""
from __future__ import annotations

import base64
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any

import cv2
import httpx
import numpy as np

from app.config import Settings
from app.ocr.factory import OPENAI_BACKENDS
from app.ocr.providers import ProviderConfig, openai_providers, provider_labels

PROBE_DIGIT = "5"
PROBE_PROMPT = 'The image shows one digit. Reply with JSON only, no markdown: {"digit": "..."}'
PROBE_TIMEOUT = 45.0

PROBE_OK = "ok"
PROBE_WARN = "warn"
PROBE_ERROR = "error"
PROBE_SKIPPED = "skipped"


def probe_image_b64() -> str:
    """Синтетическое изображение с крупной цифрой 5 (JPEG base64)."""
    img = np.full((96, 160, 3), 255, dtype=np.uint8)
    cv2.putText(img, PROBE_DIGIT, (48, 76), cv2.FONT_HERSHEY_SIMPLEX, 2.6, (20, 20, 20), 6)
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
    if not ok:  # pragma: no cover - cv2.imencode для JPEG не падает на валидном массиве
        raise RuntimeError("Не удалось закодировать тестовое изображение")
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _extract_json(content: str) -> dict[str, Any] | None:
    text = (content or "").strip()
    if text.startswith("```"):
        lines = [ln for ln in text.splitlines() if not ln.strip().startswith("```")]
        text = "\n".join(lines).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        obj = json.loads(text[start : end + 1])
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def _error_text(resp: httpx.Response) -> str:
    try:
        data = resp.json()
    except ValueError:
        return (resp.text or "").strip().replace("\n", " ")[:240]
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        parts = [str(err.get("message") or "").strip()]
        meta = err.get("metadata")
        if isinstance(meta, dict):
            raw = str(meta.get("raw") or "").strip()
            if raw:
                parts.append(raw)
        text = " — ".join(p for p in parts if p)
        return text[:240]
    return str(err or data)[:240]


def _result(
    provider: ProviderConfig,
    label: str,
    status: str,
    detail: str,
    *,
    hint: str = "",
    http_status: int | None = None,
    latency_ms: int | None = None,
    json_fallback: bool = False,
) -> dict[str, Any]:
    return {
        "name": provider.name,
        "base_url": provider.base_url,
        "model": provider.model,
        "label": label,
        "status": status,
        "detail": detail,
        "hint": hint,
        "http_status": http_status,
        "latency_ms": latency_ms,
        "json_fallback": json_fallback,
    }


def _probe_one(
    provider: ProviderConfig,
    label: str,
    image_b64: str,
    *,
    transport: httpx.BaseTransport | None,
    timeout: float,
) -> dict[str, Any]:
    url = f"{provider.base_url}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if provider.api_key:
        headers["Authorization"] = f"Bearer {provider.api_key}"
    env_url = "OPENAI_BASE_URL" if provider.name == "openai" else "OPENAI_2_BASE_URL"
    env_key = "OPENAI_API_KEY" if provider.name == "openai" else "OPENAI_2_API_KEY"
    env_model = "OPENAI_MODEL" if provider.name == "openai" else "OPENAI_2_MODEL"

    def payload(json_mode: bool, detail: str, effort: str) -> dict[str, Any]:
        image_url: dict[str, Any] = {"url": f"data:image/jpeg;base64,{image_b64}"}
        if detail:
            image_url["detail"] = detail
        body: dict[str, Any] = {
            "model": provider.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": PROBE_PROMPT},
                        {"type": "image_url", "image_url": image_url},
                    ],
                }
            ],
            "temperature": 0,
            "max_tokens": 60,
            "stream": False,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        if effort:
            body["reasoning_effort"] = effort
        return body

    started = time.perf_counter()
    fallback = False
    try:
        with httpx.Client(timeout=timeout, transport=transport) as client:
            resp = client.post(
                url,
                json=payload(provider.json_mode, provider.detail, provider.reasoning_effort),
                headers=headers,
            )
            if resp.status_code in (400, 422) and (
                provider.json_mode or provider.detail or provider.reasoning_effort
            ):
                # Провайдер не поддерживает response_format/detail/reasoning_effort —
                # как и адаптер, повторяем без них.
                fallback = True
                resp = client.post(url, json=payload(False, "", ""), headers=headers)
    except httpx.TimeoutException:
        return _result(
            provider, label, PROBE_ERROR,
            f"провайдер не ответил за {timeout:.0f} с ({provider.base_url})",
            hint=f"Проверьте {env_url} и доступность сети; попробуйте увеличить OCR_TIMEOUT_SECONDS.",
        )
    except httpx.HTTPError as exc:
        return _result(
            provider, label, PROBE_ERROR,
            f"провайдер недоступен: {exc.__class__.__name__}: {str(exc)[:140]}",
            hint=f"Проверьте {env_url} и доступность сети.",
        )
    latency_ms = int((time.perf_counter() - started) * 1000)
    fb_note = " · JSON-режим/detail не поддержаны (fallback)" if fallback else ""

    code = resp.status_code
    if code in (401, 403):
        return _result(
            provider, label, PROBE_ERROR,
            f"HTTP {code}: провайдер отклонил ключ",
            hint=f"Проверьте {env_key}.", http_status=code, latency_ms=latency_ms, json_fallback=fallback,
        )
    if code == 402:
        return _result(
            provider, label, PROBE_ERROR,
            f"HTTP 402: {_error_text(resp)}",
            hint="Пополните баланс у провайдера — даже бесплатные модели могут требовать неотрицательный баланс.",
            http_status=code, latency_ms=latency_ms, json_fallback=fallback,
        )
    if code == 404:
        return _result(
            provider, label, PROBE_ERROR,
            f"HTTP 404: модель {provider.model} недоступна ({_error_text(resp)})",
            hint=f"Проверьте {env_model} и {env_url}.", http_status=code, latency_ms=latency_ms, json_fallback=fallback,
        )
    if code == 429:
        retry_after = resp.headers.get("retry-after")
        extra = f" · Retry-After: {retry_after}" if retry_after else ""
        return _result(
            provider, label, PROBE_WARN,
            f"HTTP 429: {_error_text(resp)}{extra}{fb_note}",
            hint="Провайдер ограничил запросы (лимит модели/аккаунта или общий пул). Повторите позже, "
                 "смените модель/провайдера или используйте платный тариф.",
            http_status=code, latency_ms=latency_ms, json_fallback=fallback,
        )
    if code >= 400:
        return _result(
            provider, label, PROBE_ERROR,
            f"HTTP {code}: {_error_text(resp)}{fb_note}",
            hint=f"Проверьте {env_url} и {env_model}.",
            http_status=code, latency_ms=latency_ms, json_fallback=fallback,
        )

    try:
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        return _result(
            provider, label, PROBE_ERROR,
            f"HTTP {code}, но ответ не похож на OpenAI-совместимый: {resp.text[:160]}",
            hint=f"Проверьте {env_url}: нужен эндпоинт /chat/completions.",
            http_status=code, latency_ms=latency_ms, json_fallback=fallback,
        )
    if isinstance(content, list):
        content = "".join(
            str(p.get("text") or p.get("content") or "") if isinstance(p, dict) else str(p)
            for p in content
        )
    content = str(content or "")
    parsed = _extract_json(content)
    if parsed is None:
        return _result(
            provider, label, PROBE_WARN,
            f"ответил за {latency_ms} мс, но не в формате JSON: {content.strip()[:120]!r}{fb_note}",
            hint="Модель не соблюдает JSON-формат — при распознавании сработает повтор с напоминанием о схеме.",
            http_status=code, latency_ms=latency_ms, json_fallback=fallback,
        )
    digit = str(parsed.get("digit", "")).strip()
    if digit != PROBE_DIGIT:
        return _result(
            provider, label, PROBE_WARN,
            f"ответил за {latency_ms} мс, но цифру прочитал неверно: {content.strip()[:120]!r}{fb_note}",
            hint="Модель может ошибаться на рукописном тексте — проверьте качество на реальном фото или выберите другую модель.",
            http_status=code, latency_ms=latency_ms, json_fallback=fallback,
        )
    return _result(
        provider, label, PROBE_OK,
        f"ответил за {latency_ms} мс · цифра распознана · JSON корректен{fb_note}",
        http_status=code, latency_ms=latency_ms, json_fallback=fallback,
    )


def probe_providers(
    settings: Settings | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
    timeout: float = PROBE_TIMEOUT,
) -> dict[str, Any]:
    """Отправить тестовый запрос каждому настроенному OpenAI-совместимому провайдеру."""
    from app.config import get_settings

    settings = settings or get_settings()
    backend = (settings.ocr_backend or "").strip().lower()
    providers = openai_providers(settings)
    checked_at = datetime.now(timezone.utc).isoformat()

    def skipped(summary: str) -> dict[str, Any]:
        return {"status": PROBE_SKIPPED, "summary": summary, "checked_at": checked_at, "results": []}

    if not providers or not providers[0].model:
        return skipped("OpenAI-совместимые провайдеры не настроены (укажите OPENAI_MODEL).")
    if backend not in OPENAI_BACKENDS and not any(p.api_key for p in providers):
        return skipped(
            f"OCR_BACKEND={backend}: внешние провайдеры не настроены (OPENAI_API_KEY пуст) — "
            f"проверка доступна для OCR_BACKEND=openai."
        )

    labels = provider_labels(providers)
    image_b64 = probe_image_b64()
    if len(providers) == 1:
        results = [
            _probe_one(providers[0], labels[0], image_b64, transport=transport, timeout=timeout)
        ]
    else:
        with ThreadPoolExecutor(max_workers=len(providers)) as pool:
            futures = [
                pool.submit(
                    _probe_one, p, label, image_b64, transport=transport, timeout=timeout
                )
                for p, label in zip(providers, labels)
            ]
            results = [f.result() for f in futures]

    statuses = {r["status"] for r in results}
    if PROBE_ERROR in statuses:
        overall = PROBE_ERROR
        bad = [r["label"] for r in results if r["status"] == PROBE_ERROR]
        summary = f"Есть недоступные провайдеры: {', '.join(bad)}"
    elif PROBE_WARN in statuses:
        overall = PROBE_WARN
        bad = [r["label"] for r in results if r["status"] == PROBE_WARN]
        summary = f"Провайдеры отвечают, но есть замечания: {', '.join(bad)}"
    else:
        overall = PROBE_OK
        summary = "Все провайдеры ответили корректно (изображение + JSON)"
    return {
        "status": overall,
        "summary": summary,
        "checked_at": checked_at,
        "results": results,
    }


__all__ = [
    "PROBE_DIGIT",
    "PROBE_ERROR",
    "PROBE_OK",
    "PROBE_PROMPT",
    "PROBE_SKIPPED",
    "PROBE_TIMEOUT",
    "PROBE_WARN",
    "probe_image_b64",
    "probe_providers",
]
