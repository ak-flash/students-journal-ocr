"""Pydantic-схемы API."""
from __future__ import annotations

from pydantic import BaseModel, Field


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


class RecognizeRequest(BaseModel):
    sync: bool = False
