"""Pydantic-схемы API."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.config import get_settings
from app.files import ensure_allowed_photo


class JournalCreated(BaseModel):
    id: int
    group: str
    title: str
    status: str


class CountsPatch(BaseModel):
    """Количества оценок студента (источник истины)."""

    reg2: int = Field(default=0, ge=0, description="Обычных двоек")
    reg3: int = Field(default=0, ge=0, description="Обычных троек")
    reg4: int = Field(default=0, ge=0, description="Обычных четвёрок")
    reg5: int = Field(default=0, ge=0, description="Обычных пятёрок")
    reg_nb: int = Field(default=0, ge=0, description="Обычных «нб» (не был)")
    fin2: int = Field(default=0, ge=0, description="Итоговых двоек")
    fin3: int = Field(default=0, ge=0, description="Итоговых троек")
    fin4: int = Field(default=0, ge=0, description="Итоговых четвёрок")
    fin5: int = Field(default=0, ge=0, description="Итоговых пятёрок")


class RecalcResponse(BaseModel):
    journal_id: int
    students: int


class CompareRequest(BaseModel):
    reference_id: int


class ReferenceImport(BaseModel):
    """Ручной разбор журнала в формате reference_*.json."""

    model_config = ConfigDict(extra="allow")

    group: str | None = None
    title: str | None = None
    photo: str | None = None
    year: int | None = None
    note: str | None = None
    columns: list[str | dict[str, Any]] = Field(min_length=1)
    students: list[dict[str, Any]] = Field(min_length=1)

    @field_validator("photo")
    @classmethod
    def _validate_photo(cls, value: str | None) -> str | None:
        return ensure_allowed_photo(value, get_settings())
