"""Разрешение настроек OpenAI-совместимых провайдеров (основной + второй для сверки).

Провайдер №1 задаётся ``OPENAI_*``, провайдер №2 — ``OPENAI_2_*`` (свой base URL, ключ и
модель, то есть это может быть совсем другой сервис). Если у второго провайдера не указан
``OPENAI_2_BASE_URL``, он работает через тот же эндпоинт, что и основной (совместимость с
``OPENAI_MODEL_2``). Незаполненные параметры второго провайдера наследуются от первого.
"""
from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass
from urllib.parse import urlparse

from app.config import Settings

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.openai.com/v1"
PREPROCESS_MODES = ("none", "enhance")
_BOOL_TRUE = ("1", "true", "yes", "on")
_BOOL_FALSE = ("0", "false", "no", "off")


@dataclass(frozen=True)
class ProviderConfig:
    """Один провайдер + одна модель, которую у него спрашиваем."""

    name: str  # "openai" (основной) | "openai_2" (второй)
    base_url: str
    api_key: str
    model: str
    detail: str = "high"
    json_mode: bool = True
    preprocess: str = "enhance"
    max_side: int = 1600
    reasoning_effort: str = ""

    @property
    def endpoint_key(self) -> tuple[str, str]:
        return self.base_url, self.api_key

    @property
    def host(self) -> str:
        return _host(self.base_url)


@dataclass(frozen=True)
class ProviderGroup:
    """Эндпоинт (base_url + ключ) и все модели, которые у него спрашиваются."""

    base_url: str
    api_key: str
    providers: tuple[ProviderConfig, ...]

    @property
    def models(self) -> list[str]:
        return [p.model for p in self.providers]

    @property
    def host(self) -> str:
        return _host(self.base_url)


def _host(base_url: str) -> str:
    try:
        netloc = urlparse(base_url).netloc
    except ValueError:  # pragma: no cover
        netloc = ""
    return (netloc or base_url).lower()


def normalize_preprocess(value: str | None, default: str = "enhance") -> str:
    v = (value or "").strip().lower()
    return v if v in PREPROCESS_MODES else default


def _opt_bool(value: str | None, *, name: str = "") -> bool | None:
    s = (value or "").strip().lower()
    if not s:
        return None
    if s in _BOOL_TRUE:
        return True
    if s in _BOOL_FALSE:
        return False
    logger.warning(
        "Некорректное значение %s=%r: ожидается true/false — параметр проигнорирован",
        name or "bool-настройки", value,
    )
    return None


def _opt_int(value: str | None, *, name: str = "") -> int | None:
    s = (value or "").strip()
    if not s:
        return None
    try:
        n = int(s)
    except ValueError:
        logger.warning(
            "Некорректное значение %s=%r: ожидается целое положительное число — параметр проигнорирован",
            name or "int-настройки", value,
        )
        return None
    if n <= 0:
        logger.warning(
            "Некорректное значение %s=%r: ожидается целое положительное число — параметр проигнорирован",
            name or "int-настройки", value,
        )
        return None
    return n


def provider_config_warnings(settings: Settings) -> list[str]:
    """Предупреждения о некорректных необязательных настройках провайдеров."""
    warnings: list[str] = []
    raw_bool = (settings.openai_2_json_mode or "").strip()
    if raw_bool and raw_bool.lower() not in (*_BOOL_TRUE, *_BOOL_FALSE):
        warnings.append(
            f"OPENAI_2_JSON_MODE={raw_bool!r}: ожидается true/false — используется значение основного провайдера"
        )
    raw_int = (settings.openai_2_max_side or "").strip()
    if raw_int:
        try:
            n = int(raw_int)
        except ValueError:
            n = 0
        if n <= 0:
            warnings.append(
                f"OPENAI_2_MAX_SIDE={raw_int!r}: ожидается целое положительное число — используется значение основного провайдера"
            )
    return warnings


def _opt_detail(value: str | None, inherited: str) -> str:
    """Детализация изображения: пусто — как у основного; "none"/"off" — не передавать."""
    s = (value or "").strip()
    if not s:
        return inherited
    if s.lower() in ("none", "off", "-"):
        return ""
    return s


def _opt_effort(value: str | None, inherited: str) -> str:
    """Усилие reasoning-модели: пусто — как у основного; "off"/"-" — не передавать."""
    s = (value or "").strip()
    if not s:
        return inherited
    if s.lower() in ("off", "-"):
        return ""
    return s.lower()


def openai_providers(settings: Settings) -> list[ProviderConfig]:
    """Список провайдеров для опроса: основной и (если настроен) второй."""
    base1 = (settings.openai_base_url or DEFAULT_BASE_URL).strip().rstrip("/") or DEFAULT_BASE_URL
    primary = ProviderConfig(
        name="openai",
        base_url=base1,
        api_key=(settings.openai_api_key or "").strip(),
        model=(settings.openai_model or "").strip(),
        detail=_opt_detail(settings.openai_vision_detail, ""),
        json_mode=bool(settings.openai_json_mode),
        preprocess=normalize_preprocess(settings.openai_preprocess),
        max_side=int(settings.openai_max_side or 1600),
        reasoning_effort=(settings.openai_reasoning_effort or "").strip().lower(),
    )
    out = [primary]

    model2 = (settings.openai_2_model or settings.openai_model_2 or "").strip()
    if not model2:
        return out

    explicit_base = (settings.openai_2_base_url or "").strip().rstrip("/")
    base2 = explicit_base or primary.base_url
    if explicit_base and explicit_base != primary.base_url:
        # Другой сервис: ключ только из OPENAI_2_API_KEY (пусто — локальный сервер без ключа).
        key2 = (settings.openai_2_api_key or "").strip()
    else:
        # Тот же провайдер: ключ можно не дублировать.
        key2 = (settings.openai_2_api_key or "").strip() or primary.api_key

    json_mode2 = _opt_bool(settings.openai_2_json_mode, name="OPENAI_2_JSON_MODE")
    max_side2 = _opt_int(settings.openai_2_max_side, name="OPENAI_2_MAX_SIDE")
    prep2 = (settings.openai_2_preprocess or "").strip()
    second = ProviderConfig(
        name="openai_2",
        base_url=base2,
        api_key=key2,
        model=model2,
        detail=_opt_detail(settings.openai_2_vision_detail, primary.detail),
        json_mode=primary.json_mode if json_mode2 is None else json_mode2,
        preprocess=normalize_preprocess(prep2, default=primary.preprocess) if prep2 else primary.preprocess,
        max_side=max_side2 if max_side2 is not None else primary.max_side,
        reasoning_effort=_opt_effort(settings.openai_2_reasoning_effort, primary.reasoning_effort),
    )
    # Полный дубль (тот же эндпоинт, ключ и модель) не нужен.
    if second.endpoint_key == primary.endpoint_key and second.model == primary.model:
        return out
    out.append(second)
    return out


def provider_labels(providers: list[ProviderConfig]) -> list[str]:
    """Подписи для UI/кандидатов: имя модели; при совпадении имён — с хостом провайдера."""
    counts = Counter(p.model for p in providers)
    labels: list[str] = []
    for p in providers:
        if counts[p.model] > 1:
            labels.append(f"{p.model} · {p.host}")
        else:
            labels.append(p.model)
    return labels


def group_providers(providers: list[ProviderConfig]) -> list[ProviderGroup]:
    """Сгруппировать провайдеров по эндпоинту (base_url + api_key)."""
    groups: list[tuple[str, str, list[ProviderConfig]]] = []
    for p in providers:
        for base, key, items in groups:
            if (base, key) == p.endpoint_key:
                items.append(p)
                break
        else:
            groups.append((p.base_url, p.api_key, [p]))
    return [ProviderGroup(base_url=b, api_key=k, providers=tuple(items)) for b, k, items in groups]


__all__ = [
    "DEFAULT_BASE_URL",
    "PREPROCESS_MODES",
    "ProviderConfig",
    "ProviderGroup",
    "group_providers",
    "normalize_preprocess",
    "openai_providers",
    "provider_config_warnings",
    "provider_labels",
]
