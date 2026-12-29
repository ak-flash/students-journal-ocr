"""Фабрика OCR-адаптера по настройкам."""
from __future__ import annotations

from app.config import Settings, get_settings
from app.ocr.base import OcrAdapter, OcrCell, OcrColumn, OcrError, OcrResult, OcrStudent, parse_vlm_json
from app.ocr.ensemble import EnsembleOcr
from app.ocr.openai_compat import OpenAiCompatOcr
from app.ocr.prompt import OCR_JSON_SCHEMA, VLM_PROMPT
from app.ocr.providers import ProviderConfig, openai_providers, provider_labels
from app.ocr.stub import StubOcrAdapter, sidecar_path

OPENAI_BACKENDS = ("openai", "openai_compatible", "openai-compatible", "compatible")


def _openai_adapter(settings: Settings, provider: ProviderConfig, label: str) -> OpenAiCompatOcr:
    return OpenAiCompatOcr(
        base_url=provider.base_url,
        api_key=provider.api_key,
        model=provider.model,
        timeout=settings.ocr_timeout_seconds,
        max_side=provider.max_side,
        preprocess=provider.preprocess,
        detail=provider.detail,
        json_mode=provider.json_mode,
        reasoning_effort=provider.reasoning_effort,
        label=label,
        max_retries=settings.ocr_max_retries,
        retry_backoff=settings.ocr_retry_backoff_seconds,
    )


def get_ocr_adapter(name: str | None = None, settings: Settings | None = None) -> OcrAdapter:
    settings = settings or get_settings()
    backend = (name or settings.ocr_backend or "openai").strip().lower()
    if backend == "stub":
        return StubOcrAdapter()
    if backend in OPENAI_BACKENDS:
        providers = openai_providers(settings)
        if not providers or not providers[0].model:
            raise ValueError("Не задана модель: укажите OPENAI_MODEL (и при желании OPENAI_2_MODEL)")
        labels = provider_labels(providers)
        adapters = [_openai_adapter(settings, p, label) for p, label in zip(providers, labels)]
        if len(adapters) == 1:
            return adapters[0]
        # Два (и более) провайдера/модели — перекрёстная проверка и подсветка расхождений.
        return EnsembleOcr(adapters, name="openai")
    raise ValueError(
        f"Неизвестный OCR_BACKEND: {backend!r} (ожидается openai; stub — только для тестов/демо)"
    )


__all__ = [
    "OCR_JSON_SCHEMA",
    "OPENAI_BACKENDS",
    "OcrAdapter",
    "OcrCell",
    "OcrColumn",
    "OcrError",
    "OcrResult",
    "OcrStudent",
    "OpenAiCompatOcr",
    "StubOcrAdapter",
    "VLM_PROMPT",
    "get_ocr_adapter",
    "parse_vlm_json",
    "sidecar_path",
]
