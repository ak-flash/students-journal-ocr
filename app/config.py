"""Настройки приложения (переменные окружения / .env)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(BASE_DIR / ".env"), env_file_encoding="utf-8", extra="ignore")

    app_title: str = "Students Journal OCR"

    database_url: str = f"sqlite:///{(BASE_DIR / 'data' / 'students_rating.sqlite3').as_posix()}"

    # openai — внешний OpenAI-совместимый API (алиасы openai_compatible и т.п.);
    # stub — заглушка, читающая <фото>.ocr.json (только тесты и демо без сети).
    ocr_backend: str = "openai"

    # OpenAI-совместимый провайдер №1 (основной): OpenAI, OpenRouter, vLLM, LM Studio и др.
    openai_base_url: str = "https://api.openai.com/v1"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    openai_vision_detail: str = "high"  # low | high | auto (пусто — не передавать)
    openai_json_mode: bool = True  # response_format={"type":"json_object"}
    # Предобработка фото перед отправкой: none (только resize) | enhance (deskew + CLAHE + резкость)
    openai_preprocess: str = "enhance"
    openai_max_side: int = 1600
    # Усилие «размышлений» reasoning-моделей: none | low | medium | high | xhigh.
    # Пусто — не передавать. Без "none" reasoning-модель тратит лимит токенов на
    # размышления, и JSON-ответ обрезается (finish_reason=length).
    openai_reasoning_effort: str = ""

    # Провайдер №2 (необязательно) для перекрёстной проверки — может быть совсем другой сервис:
    # свой URL, ключ и модель. Если OPENAI_2_BASE_URL пуст — используется тот же провайдер,
    # что и у основного (тогда достаточно OPENAI_2_MODEL). Пустые необязательные поля
    # (детализация, json_mode, предобработка, max_side) наследуются от основного провайдера.
    openai_2_base_url: str = ""
    openai_2_api_key: str = ""
    openai_2_model: str = ""
    openai_2_vision_detail: str = ""  # пусто — как у основного; "none" — не передавать detail
    openai_2_json_mode: str = ""  # пусто — как у основного; true | false
    openai_2_preprocess: str = ""  # пусто — как у основного; none | enhance
    openai_2_max_side: str = ""  # пусто — как у основного; целое число
    openai_2_reasoning_effort: str = ""  # пусто — как у основного; none | low | medium | high | xhigh

    # Устаревшее имя для второй модели у того же провайдера (совместимость).
    openai_model_2: str = ""

    ocr_timeout_seconds: float = 600.0
    ocr_min_confidence: float = 0.60
    # Повторы запроса к OCR-провайдеру при 429/5xx (Retry-After учитывается).
    ocr_max_retries: int = 2
    ocr_retry_backoff_seconds: float = 1.0

    upload_dir: Path = BASE_DIR / "data" / "uploads"
    cell_dir: Path = BASE_DIR / "data" / "cells"

    # Защита API: если задан API_KEY, изменяющие запросы требуют заголовок X-API-Key.
    api_key: str = ""
    # Максимальный размер загружаемого фото (30 МБ по умолчанию).
    max_upload_bytes: int = 30 * 1024 * 1024
    # Минимальный интервал между активными проверками провайдеров (секунды, 0 — выключено).
    probe_rate_limit_seconds: float = 5.0

    @property
    def upload_path(self) -> Path:
        p = Path(self.upload_dir)
        return p if p.is_absolute() else (BASE_DIR / p)

    @property
    def cell_path(self) -> Path:
        p = Path(self.cell_dir)
        return p if p.is_absolute() else (BASE_DIR / p)


@lru_cache
def get_settings() -> Settings:
    return Settings()
