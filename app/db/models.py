"""ORM-модели по разделу 2.4 плана.

Схема совместима с MySQL 8 и SQLite (для тестов/локального запуска без Docker):
используются переносимые типы, ``ENUM`` заменён на ``VARCHAR`` + CHECK.
Источник истины — счётчики оценок в ``student_results`` (пользователь вводит
количество оценок 2–5 и «нб» отдельно для обычных и итоговых); средние и итог
пересчитываются по ним.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

GRADE_SOURCES = ("ocr", "manual")
COLUMN_KINDS = ("lesson", "final", "credit")
JOURNAL_STATUSES = ("uploaded", "processing", "recognized", "failed")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Group(Base):
    __tablename__ = "groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)

    students: Mapped[list["Student"]] = relationship(back_populates="group")
    journals: Mapped[list["Journal"]] = relationship(back_populates="group")


class Journal(Base):
    __tablename__ = "journals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    photo_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="uploaded")
    # Предупреждения распознавания, которые нельзя пересчитать по таблице
    # (например, сбой одной из моделей ансамбля): JSON-массив строк.
    warnings_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    group: Mapped["Group"] = relationship(back_populates="journals")
    columns: Mapped[list["JournalColumn"]] = relationship(
        back_populates="journal", cascade="all, delete-orphan", order_by="JournalColumn.col_idx"
    )
    cells: Mapped[list["JournalCell"]] = relationship(back_populates="journal", cascade="all, delete-orphan")
    results: Mapped[list["StudentResultRow"]] = relationship(back_populates="journal", cascade="all, delete-orphan")


class Student(Base):
    __tablename__ = "students"
    __table_args__ = (
        UniqueConstraint("group_id", "number", name="uq_students_group_number"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), nullable=False, index=True)
    number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name_raw: Mapped[str | None] = mapped_column(String(255), nullable=True)

    group: Mapped["Group"] = relationship(back_populates="students")
    cells: Mapped[list["JournalCell"]] = relationship(back_populates="student")
    grades: Mapped[list["Grade"]] = relationship(back_populates="student")
    results: Mapped[list["StudentResultRow"]] = relationship(back_populates="student")


class JournalColumn(Base):
    __tablename__ = "journal_columns"
    __table_args__ = (
        UniqueConstraint("journal_id", "col_idx", name="uq_journal_columns_journal_col"),
        CheckConstraint("kind IN ('lesson','final','credit')", name="ck_journal_columns_kind"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    journal_id: Mapped[int] = mapped_column(ForeignKey("journals.id", ondelete="CASCADE"), nullable=False, index=True)
    col_idx: Mapped[int] = mapped_column(Integer, nullable=False)
    header_raw: Mapped[str | None] = mapped_column(String(512), nullable=True)
    date: Mapped[date | None] = mapped_column(Date, nullable=True)
    topic: Mapped[str | None] = mapped_column(String(512), nullable=True)
    is_final: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="lesson")
    # Номер занятия (0, 1, ...): у одного занятия может быть две колонки (два столбца пары).
    # У итоговых и зачётных колонок — None.
    lesson_no: Mapped[int | None] = mapped_column(Integer, nullable=True)

    journal: Mapped["Journal"] = relationship(back_populates="columns")
    cells: Mapped[list["JournalCell"]] = relationship(back_populates="column")
    grades: Mapped[list["Grade"]] = relationship(back_populates="column")


class JournalCell(Base):
    __tablename__ = "journal_cells"
    __table_args__ = (
        UniqueConstraint("journal_id", "student_id", "column_id", name="uq_journal_cells_pos"),
        Index("ix_journal_cells_journal_student", "journal_id", "student_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    journal_id: Mapped[int] = mapped_column(ForeignKey("journals.id", ondelete="CASCADE"), nullable=False)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    column_id: Mapped[int] = mapped_column(ForeignKey("journal_columns.id", ondelete="CASCADE"), nullable=False)
    row_idx: Mapped[int] = mapped_column(Integer, nullable=False)
    col_idx: Mapped[int] = mapped_column(Integer, nullable=False)
    bbox_x: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bbox_y: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bbox_w: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bbox_h: Mapped[int | None] = mapped_column(Integer, nullable=True)
    raw_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_final: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    needs_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Варианты моделей при расхождении (JSON-массив): [{"model", "raw_text", "values", ...}].
    # Пока поле не пустое, ячейка считается спорной; после выбора пользователем очищается.
    candidates_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    journal: Mapped["Journal"] = relationship(back_populates="cells")
    student: Mapped["Student"] = relationship(back_populates="cells")
    column: Mapped["JournalColumn"] = relationship(back_populates="cells")
    grades: Mapped[list["Grade"]] = relationship(back_populates="cell", cascade="all, delete-orphan")


class Grade(Base):
    __tablename__ = "grades"
    __table_args__ = (
        CheckConstraint("value BETWEEN 1 AND 5", name="ck_grades_value"),
        CheckConstraint("source IN ('ocr','manual')", name="ck_grades_source"),
        Index("ix_grades_student_final", "student_id", "is_final"),
        Index("ix_grades_journal_student", "journal_id", "student_id"),
        Index("ix_grades_cell", "cell_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    cell_id: Mapped[int | None] = mapped_column(ForeignKey("journal_cells.id", ondelete="CASCADE"), nullable=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    journal_id: Mapped[int] = mapped_column(ForeignKey("journals.id", ondelete="CASCADE"), nullable=False)
    column_id: Mapped[int | None] = mapped_column(ForeignKey("journal_columns.id", ondelete="SET NULL"), nullable=True)
    value: Mapped[int] = mapped_column(Integer, nullable=False)
    is_final: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source: Mapped[str] = mapped_column(String(10), nullable=False, default="ocr")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    cell: Mapped["JournalCell | None"] = relationship(back_populates="grades")
    student: Mapped["Student"] = relationship(back_populates="grades")
    journal: Mapped["Journal"] = relationship()
    column: Mapped["JournalColumn | None"] = relationship(back_populates="grades")


class StudentResultRow(Base):
    __tablename__ = "student_results"
    __table_args__ = (
        UniqueConstraint("journal_id", "student_id", name="uq_student_results_journal_student"),
        Index("ix_student_results_student", "student_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    journal_id: Mapped[int] = mapped_column(ForeignKey("journals.id", ondelete="CASCADE"), nullable=False)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    # Счётчики обычных оценок (источник истины): 2–5 и «нб» (нет на паре/пропуск).
    reg2: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reg3: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reg4: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reg5: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reg_nb: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Счётчики итоговых оценок (источник истины): 2–5.
    fin2: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fin3: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fin4: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fin5: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Распределение проверочной OCR-модели для подсветки расхождений:
    # JSON {"reg2": .., "reg3": .., "reg4": .., "reg5": .., "fin2": .., ...}.
    # None — расхождений нет / проверочная модель не использовалась.
    second_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Сводный гистограммный итог (обычные + итоговые) — для выгрузок.
    cnt2: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cnt3: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cnt4: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cnt5: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    n_regular: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    avg_regular: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    n_final: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    avg_final: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    n_credit: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    avg_credit: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    final_score: Mapped[Decimal | None] = mapped_column(Numeric(3, 1), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="no_data")

    journal: Mapped["Journal"] = relationship(back_populates="results")
    student: Mapped["Student"] = relationship(back_populates="results")
