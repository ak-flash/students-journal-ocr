"""Pydantic-схемы API."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class JournalCreated(BaseModel):
    id: int
    group: str
    title: str
    status: str


class CellPatch(BaseModel):
    raw_text: str | None = Field(default=None, description="Сырой текст ячейки, например «4+» или «3+3»")
    values: list[int] | None = Field(default=None, description="Явный список оценок (приоритет над raw_text)")
    reviewed_by: str = "ui"
    action: Literal["confirm", "dismiss"] | None = Field(
        default=None,
        description=(
            "confirm — принять вариант проверочной модели (нужен raw_text/values); "
            "dismiss — отклонить предложение и оставить оценку ведущей модели"
        ),
    )


class ColumnPatch(BaseModel):
    kind: Literal["lesson", "final", "credit"] | None = Field(
        default=None, description="Тип колонки: lesson — занятие, final — итоговая, credit — зачёт"
    )
    is_final: bool | None = Field(
        default=None, description="Совместимость: true -> итоговая, false -> занятие"
    )


class ColumnCreate(BaseModel):
    kind: Literal["lesson", "final", "credit"] = Field(
        default="lesson", description="Тип новой колонки: lesson — занятие, final — итоговая, credit — зачёт"
    )
    header_raw: str | None = Field(default=None, description="Заголовок колонки (по умолчанию «Занятие N»)")


class ColumnResponse(BaseModel):
    id: int
    journal_id: int
    col_idx: int
    is_final: bool
    kind: str
    lesson_no: int | None = None
    ignored_ones: int = 0


class CellResponse(BaseModel):
    id: int
    raw_text: str
    values: list[int]
    needs_review: bool
    confidence: float | None = None
    journal_id: int
    student_id: int


class RecalcResponse(BaseModel):
    journal_id: int
    students: int


class CompareRequest(BaseModel):
    reference_id: int


class RecognizeRequest(BaseModel):
    sync: bool = False
