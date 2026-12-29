"""Сервисный слой: загрузка журналов, OCR-результат в счётчики, пересчёт, отчёты.

Источник истины — счётчики оценок в ``student_results``: ``reg2..reg5``,
``reg_nb`` (обычные и «нб») и ``fin2..fin5`` (итоговые). Средние и итог
пересчитываются по ним; матрица оценок по занятиям не хранится.
"""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.calc import STATUS_CREDIT_ONLY, StudentResult, compute_from_counts, compute_student
from app.config import Settings, get_settings
from app.files import ensure_allowed_photo, resolve_photo
from app.db import (
    Grade,
    Group,
    Journal,
    JournalCell,
    JournalColumn,
    Student,
    StudentResultRow,
)
from app.ocr.base import OcrResult
from app.parsing import classify_column, clean_full_name, normalize_cell, parse_student_header
from app.parsing.normalize import REASON_ABSENCE

GRADE_STATUS_LABELS = {
    "ok": "ok",
    "no_final": "нет итоговых",
    "no_regular": "нет обычных",
    "no_data": "нет оценок",
    "credit_only": "только зачёт",
}

# Поля-счётчики (источник истины).
COUNT_FIELDS = ("reg2", "reg3", "reg4", "reg5", "reg_nb", "fin2", "fin3", "fin4", "fin5")
_ONE_DECIMAL = Decimal("0.1")


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- #
# Группы, студенты
# --------------------------------------------------------------------------- #

def get_or_create_group(db: Session, name: str, comment: str | None = None) -> Group:
    name = (name or "").strip() or "Без группы"
    group = db.scalar(select(Group).where(Group.name == name))
    if group is None:
        group = Group(name=name, comment=comment)
        db.add(group)
        db.flush()
    return group


def get_or_create_student(
    db: Session,
    group_id: int,
    *,
    number: int | None,
    full_name_raw: str | None,
) -> Student:
    """Найти студента в группе (по ФИО, иначе по номеру) или создать нового.

    ФИО надёжнее номера: ошибка OCR в номере не должна привязывать строку
    к чужому студенту, поэтому сначала ищем по очищенному ФИО и только потом
    по номеру.
    """
    raw = (full_name_raw or "").strip()
    name = clean_full_name(raw)
    number_from_raw, _ = parse_student_header(raw)
    number = number if number is not None else number_from_raw

    student: Student | None = None
    if name:
        student = db.scalar(select(Student).where(Student.group_id == group_id, Student.full_name == name))
    if student is None and number is not None:
        student = db.scalar(select(Student).where(Student.group_id == group_id, Student.number == number))
    if student is None:
        if not name:
            name = f"Студент {number if number is not None else '?'}"
        student = Student(group_id=group_id, number=number, full_name=name, full_name_raw=raw or name)
        db.add(student)
        db.flush()
    else:
        # Уточняем сырое ФИО/номер, если появились новые данные.
        if raw and not student.full_name_raw:
            student.full_name_raw = raw
        if student.number is None and number is not None:
            student.number = number
    return student


def remove_student_from_journal(db: Session, journal_id: int, student_id: int) -> dict[str, Any]:
    """Убрать студента из журнала: удалить его итоги и устаревшие ячейки, пересчитать журнал.

    Нужно, когда строка была ошибочно распознана как студент. Если запись студента
    больше нигде не используется (нет итогов ни в одном журнале), она удаляется из
    группы, чтобы не мешала следующему распознаванию.
    """
    journal = db.get(Journal, journal_id)
    if journal is None:
        raise ValueError(f"Журнал {journal_id} не найден")
    student = db.get(Student, student_id)
    if student is None:
        raise ValueError(f"Студент {student_id} не найден")
    full_name = student.full_name

    n_grades = int(db.execute(
        delete(Grade).where(Grade.journal_id == journal_id, Grade.student_id == student_id)
    ).rowcount or 0)
    n_cells = int(db.execute(
        delete(JournalCell).where(JournalCell.journal_id == journal_id, JournalCell.student_id == student_id)
    ).rowcount or 0)
    n_results = int(db.execute(
        delete(StudentResultRow).where(
            StudentResultRow.journal_id == journal_id, StudentResultRow.student_id == student_id
        )
    ).rowcount or 0)
    db.flush()

    student_deleted = False
    if n_cells or n_grades or n_results:
        left = 0
        left += int(db.scalar(select(func.count()).select_from(JournalCell).where(
            JournalCell.student_id == student_id)) or 0)
        left += int(db.scalar(select(func.count()).select_from(Grade).where(
            Grade.student_id == student_id)) or 0)
        left += int(db.scalar(select(func.count()).select_from(StudentResultRow).where(
            StudentResultRow.student_id == student_id)) or 0)
        if not left:
            db.execute(delete(Student).where(Student.id == student_id))
            student_deleted = True
    db.flush()

    rows = recalc_journal(db, journal_id)
    return {
        "journal_id": journal_id,
        "student_id": student_id,
        "full_name": full_name,
        "cells": n_cells,
        "grades": n_grades,
        "results": n_results,
        "student_deleted": student_deleted,
        "students": len(rows),
    }


def delete_journal(db: Session, journal_id: int) -> dict[str, Any]:
    """Удалить журнал вместе с итогами и устаревшими таблицами ячеек/оценок.

    Студенты группы, у которых после удаления не осталось данных ни в одном
    журнале, удаляются из группы, чтобы не мешали следующему распознаванию.
    Возвращает статистику и путь к фото (файл удаляет вызывающий код).
    """
    journal = db.get(Journal, journal_id)
    if journal is None:
        raise ValueError(f"Журнал {journal_id} не найден")
    title = journal.title
    group_id = journal.group_id
    photo_path = journal.photo_path

    student_ids = set(db.scalars(select(JournalCell.student_id).where(JournalCell.journal_id == journal_id)))
    student_ids |= set(db.scalars(select(Grade.student_id).where(Grade.journal_id == journal_id)))
    student_ids |= set(db.scalars(select(StudentResultRow.student_id).where(StudentResultRow.journal_id == journal_id)))

    n_grades = int(db.execute(delete(Grade).where(Grade.journal_id == journal_id)).rowcount or 0)
    n_results = int(db.execute(
        delete(StudentResultRow).where(StudentResultRow.journal_id == journal_id)
    ).rowcount or 0)
    n_cells = int(db.execute(delete(JournalCell).where(JournalCell.journal_id == journal_id)).rowcount or 0)
    n_columns = int(db.execute(
        delete(JournalColumn).where(JournalColumn.journal_id == journal_id)
    ).rowcount or 0)
    db.execute(delete(Journal).where(Journal.id == journal_id))
    db.flush()

    students_deleted = 0
    for student_id in sorted(student_ids):
        left = 0
        left += int(db.scalar(select(func.count()).select_from(JournalCell).where(
            JournalCell.student_id == student_id)) or 0)
        left += int(db.scalar(select(func.count()).select_from(Grade).where(
            Grade.student_id == student_id)) or 0)
        left += int(db.scalar(select(func.count()).select_from(StudentResultRow).where(
            StudentResultRow.student_id == student_id)) or 0)
        if not left:
            db.execute(delete(Student).where(Student.id == student_id))
            students_deleted += 1
    db.flush()
    return {
        "journal_id": journal_id,
        "title": title,
        "group_id": group_id,
        "photo_path": photo_path,
        "columns": n_columns,
        "cells": n_cells,
        "grades": n_grades,
        "results": n_results,
        "students_deleted": students_deleted,
    }


# --------------------------------------------------------------------------- #
# Счётчики и пересчёт
# --------------------------------------------------------------------------- #

def _empty_counts() -> dict[str, int]:
    return {k: 0 for k in COUNT_FIELDS}


def _round1(value: Decimal) -> Decimal:
    return value.quantize(_ONE_DECIMAL, rounding=ROUND_HALF_UP)


def _add_values(counts: dict[str, int], values: Iterable[int], *, is_final: bool) -> None:
    """Добавить значения в счётчики (учитываются только 2–5)."""
    prefix = "fin" if is_final else "reg"
    for v in values:
        iv = int(v)
        if 2 <= iv <= 5:
            counts[f"{prefix}{iv}"] += 1


def _add_absence(counts: dict[str, int], *, is_final: bool) -> None:
    if not is_final:
        counts["reg_nb"] += 1


def _credit_stats(values: Sequence[int]) -> tuple[int, Decimal | None]:
    if not values:
        return 0, None
    res = compute_student((), (), credit_grades=values)
    return res.n_credit, res.avg_credit


def _apply_credit(res: StudentResult, n_credit: int, avg_credit: Decimal | None) -> StudentResult:
    """Применить сохранённые зачёты (``n_credit``/``avg_credit``) к расчёту по счётчикам."""
    if n_credit <= 0 or avg_credit is None:
        return res
    avg = Decimal(str(avg_credit))
    if res.final_score is not None:
        score = _round1(Decimal(str(res.final_score)) + avg)
        return replace(res, n_credit=n_credit, avg_credit=avg, final_score=score)
    return replace(
        res, n_credit=n_credit, avg_credit=avg,
        final_score=_round1(avg), status=STATUS_CREDIT_ONLY,
    )


def _compute_row(
    row: StudentResultRow, *, count_finals_in_histogram: bool = True
) -> StudentResult:
    regular_counts = {
        2: int(row.reg2 or 0),
        3: int(row.reg3 or 0),
        4: int(row.reg4 or 0),
        5: int(row.reg5 or 0),
    }
    final_counts = {
        2: int(row.fin2 or 0),
        3: int(row.fin3 or 0),
        4: int(row.fin4 or 0),
        5: int(row.fin5 or 0),
    }
    res = compute_from_counts(
        regular_counts, final_counts, regular_nb=int(row.reg_nb or 0)
    )
    if not count_finals_in_histogram:
        res = replace(
            res,
            cnt2=regular_counts[2], cnt3=regular_counts[3],
            cnt4=regular_counts[4], cnt5=regular_counts[5],
        )
    return _apply_credit(res, int(row.n_credit or 0), row.avg_credit)


def _write_result(row: StudentResultRow, res: StudentResult) -> None:
    row.cnt2, row.cnt3, row.cnt4, row.cnt5 = res.cnt2, res.cnt3, res.cnt4, res.cnt5
    row.n_regular = res.n_regular
    row.avg_regular = res.avg_regular
    row.n_final = res.n_final
    row.avg_final = res.avg_final
    row.n_credit = res.n_credit
    row.avg_credit = res.avg_credit
    row.final_score = res.final_score
    row.status = res.status


def recalc_journal(
    db: Session,
    journal_id: int,
    *,
    count_finals_in_histogram: bool = True,
) -> list[StudentResultRow]:
    """Пересчитать производные поля ``student_results`` по счётчикам (источник истины)."""
    journal = db.get(Journal, journal_id)
    if journal is None:
        raise ValueError(f"Журнал {journal_id} не найден")

    rows = list(db.scalars(
        select(StudentResultRow).where(StudentResultRow.journal_id == journal_id)
    ))
    for row in rows:
        res = _compute_row(row, count_finals_in_histogram=count_finals_in_histogram)
        _write_result(row, res)

    db.flush()
    return rows


def set_student_counts(
    db: Session,
    journal_id: int,
    student_id: int,
    counts: Mapping[str, int],
) -> StudentResultRow:
    """Ручная правка счётчиков студента: сохранить количества и пересчитать итог.

    Ручная правка снимает подсветку расхождения с проверочной моделью
    (``second_json`` очищается).
    """
    journal = db.get(Journal, journal_id)
    if journal is None:
        raise ValueError(f"Журнал {journal_id} не найден")
    student = db.get(Student, student_id)
    if student is None or student.group_id != journal.group_id:
        raise ValueError(f"Студент {student_id} не найден в группе журнала")

    normalized: dict[str, int] = {}
    for key in COUNT_FIELDS:
        v = counts.get(key, 0)
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            raise ValueError(f"Некорректное количество {key}: {v!r}")
        normalized[key] = v

    row = db.scalar(select(StudentResultRow).where(
        StudentResultRow.journal_id == journal_id,
        StudentResultRow.student_id == student_id,
    ))
    if row is None:
        row = StudentResultRow(journal_id=journal_id, student_id=student_id)
        db.add(row)
    for key, value in normalized.items():
        setattr(row, key, value)
    row.second_json = None
    db.flush()

    res = _compute_row(row)
    _write_result(row, res)
    db.flush()
    return row


# --------------------------------------------------------------------------- #
# Загрузка OCR-результата
# --------------------------------------------------------------------------- #

def clear_journal_content(db: Session, journal_id: int) -> None:
    """Удалить итоги и устаревшие ячейки/оценки/колонки журнала (для повторного распознавания)."""
    db.execute(delete(Grade).where(Grade.journal_id == journal_id))
    db.execute(delete(StudentResultRow).where(StudentResultRow.journal_id == journal_id))
    db.execute(delete(JournalCell).where(JournalCell.journal_id == journal_id))
    db.execute(delete(JournalColumn).where(JournalColumn.journal_id == journal_id))
    db.flush()


def _journal_year(journal: Journal) -> int:
    try:
        return journal.uploaded_at.year
    except AttributeError:  # pragma: no cover
        return _now().year


def _ocr_column_specs(
    ocr: OcrResult, layout: Any | None, year: int
) -> dict[int, dict[str, Any]]:
    """Определить для колонок OCR только их тип (итоговая/обычная) — для агрегации."""
    specs: dict[int, dict[str, Any]] = {}
    for c in ocr.columns:
        is_final = bool(c.is_final)
        if layout is not None and hasattr(layout, "column_is_final"):
            try:
                is_final = is_final or bool(layout.column_is_final(c.col_idx))
            except Exception:  # pragma: no cover - защита от нестандартного layout
                pass
        info = classify_column(
            c.header_raw or c.topic or "", is_red=is_final,
            default_year=year, topic_raw=c.topic or None,
        )
        specs[c.col_idx] = {"is_final": bool(is_final or info.is_final)}
    # Ячейки могут ссылаться на колонки, которых нет в ocr.columns.
    for cell in ocr.cells:
        if cell.col_idx not in specs:
            is_final = bool(cell.is_final)
            if layout is not None and hasattr(layout, "column_is_final"):
                try:
                    is_final = is_final or bool(layout.column_is_final(cell.col_idx))
                except Exception:  # pragma: no cover
                    pass
            specs[cell.col_idx] = {"is_final": is_final}
    if not specs and layout is not None and getattr(layout, "n_cols", 0):
        # OCR не вернул колонок — берём геометрию из OpenCV-сетки.
        for i in range(layout.n_cols):
            specs[i] = {"is_final": bool(layout.column_is_final(i))}
    return specs


def _alt_candidate(candidates: Sequence[dict[str, Any]] | None) -> dict[str, Any] | None:
    """Альтернативный вариант проверочной модели (``primary=False``)."""
    if not candidates:
        return None
    for cand in candidates:
        if isinstance(cand, dict) and not cand.get("primary"):
            return cand
    return candidates[-1] if isinstance(candidates[-1], dict) else None


def _candidate_values(cand: dict[str, Any], *, is_final: bool) -> tuple[list[int], bool]:
    """Разобрать вариант проверочной модели: (значения, признак отсутствия)."""
    raw = cand.get("raw_text")
    parsed = normalize_cell(raw, is_final=is_final, min_confidence=0.0)
    values = list(parsed.values)
    if not values and cand.get("values"):
        lo = 2
        values = [int(v) for v in cand["values"] if lo <= int(v) <= 5]
    return values, parsed.reason == REASON_ABSENCE


def load_ocr_result(
    db: Session,
    journal: Journal,
    ocr: OcrResult,
    *,
    layout: Any | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Сохранить результат OCR в БД как счётчики оценок по студентам и пересчитать итоги.

    Матрица оценок по занятиям не сохраняется: значения всех ячеек строки
    агрегируются в количества обычных (2–5, «нб») и итоговых (2–5) оценок.
    Распределение проверочной модели при расхождениях сохраняется в ``second_json``.
    """
    settings = settings or get_settings()
    year = _journal_year(journal)
    warnings: list[str] = []

    clear_journal_content(db, journal.id)

    specs = _ocr_column_specs(ocr, layout, year)
    if specs and not any(s["is_final"] for s in specs.values()):
        warnings.append(
            "Итоговые колонки не найдены (ни по цвету, ни по шапке) — итог считается только по обычным оценкам."
        )

    # ---- студенты --------------------------------------------------------
    students_by_row: dict[int, Student] = {}
    for s in ocr.students:
        if s.row_idx in students_by_row:
            continue
        student = get_or_create_student(
            db, journal.group_id, number=s.number, full_name_raw=s.full_name_raw
        )
        students_by_row[s.row_idx] = student
    if not students_by_row:
        warnings.append("OCR не вернул ни одного студента.")
    for cell in ocr.cells:
        if cell.row_idx not in students_by_row:
            warnings.append(f"Ячейка ссылается на неизвестную строку row_idx={cell.row_idx} — пропущена.")
            break

    # ---- агрегация в счётчики -------------------------------------------
    ensemble = ocr.raw.get("ensemble") if isinstance(ocr.raw, dict) else None
    ocr_cells = {(c.row_idx, c.col_idx): c for c in ocr.cells}
    n_cells = n_grades = n_conflicts = 0
    agg: dict[int, dict[str, Any]] = {}
    for row_idx, student in sorted(students_by_row.items()):
        entry = agg.setdefault(student.id, {
            "counts": _empty_counts(),
            "second": _empty_counts(),
            "has_alt": False,
        })
        counts = entry["counts"]
        second = entry["second"]
        for col_idx in sorted(specs):
            is_final = bool(specs[col_idx]["is_final"])
            oc = ocr_cells.get((row_idx, col_idx))
            raw_text = (oc.raw_text if oc is not None else "") or ""
            ocr_conf = oc.confidence if oc is not None else None
            parsed = normalize_cell(
                raw_text, is_final=is_final, ocr_confidence=ocr_conf,
                min_confidence=settings.ocr_min_confidence,
            )
            n_cells += 1
            values = list(parsed.values)
            is_absence = parsed.reason == REASON_ABSENCE and not values
            _add_values(counts, values, is_final=is_final)
            if is_absence:
                _add_absence(counts, is_final=is_final)
            n_grades += len(values)

            conflict = bool(oc is not None and oc.conflict and oc.candidates)
            if conflict:
                n_conflicts += 1
                entry["has_alt"] = True
                alt = _alt_candidate(oc.candidates)
                if alt is not None:
                    alt_values, alt_absence = _candidate_values(alt, is_final=is_final)
                    _add_values(second, alt_values, is_final=is_final)
                    if alt_absence:
                        _add_absence(second, is_final=is_final)
                    continue
            # Нет конфликта (или нет варианта проверочной модели) — берём основное значение.
            _add_values(second, values, is_final=is_final)
            if is_absence:
                _add_absence(second, is_final=is_final)

    # ---- сохранение итогов ----------------------------------------------
    for student_id, entry in agg.items():
        second = entry["second"]
        second_json = None
        if entry["has_alt"] and second != entry["counts"]:
            second_json = json.dumps(second, ensure_ascii=False)
        row = StudentResultRow(
            journal_id=journal.id, student_id=student_id,
            second_json=second_json, **entry["counts"],
        )
        db.add(row)
    db.flush()
    recalc_journal(db, journal.id)

    # Предупреждения ансамбля моделей: сбой одной из моделей, расхождения в оценках.
    extra_warnings: list[str] = []
    if isinstance(ensemble, dict):
        for failed in ensemble.get("failed") or []:
            extra_warnings.append(
                f"Модель {failed.get('model', '?')} не ответила: {failed.get('error', 'ошибка')} — "
                f"использован результат остальных моделей."
            )
    # Эти предупреждения не выводятся из таблицы — сохраняем в журнале, чтобы UI их показывал.
    journal.warnings_json = json.dumps(extra_warnings, ensure_ascii=False) if extra_warnings else None
    warnings[:0] = extra_warnings
    if n_conflicts:
        warnings.append(
            f"Проверочная модель дала другие количества оценок ({n_conflicts} расхожд.) — "
            f"они подсвечены на счётчиках, при необходимости поправьте количество."
        )

    db.flush()
    return {
        "columns": len(specs), "students": len(agg), "cells": n_cells,
        "grades": n_grades, "conflicts": n_conflicts, "warnings": warnings,
    }


# --------------------------------------------------------------------------- #
# Эталонный ручной разбор
# --------------------------------------------------------------------------- #

def load_reference(
    db: Session,
    reference: dict[str, Any] | str | Path,
    *,
    group_name: str | None = None,
    title: str | None = None,
    photo_path: str | None = None,
) -> Journal:
    """Загрузить ручной эталон (JSON) в БД как журнал со счётчиками оценок."""
    if not isinstance(reference, dict):
        reference = json.loads(Path(reference).read_text(encoding="utf-8"))

    group = get_or_create_group(db, group_name or reference.get("group") or "Без группы")
    stored_photo = photo_path if photo_path is not None else reference.get("photo")
    stored_photo = ensure_allowed_photo(stored_photo)
    journal = Journal(
        group_id=group.id,
        title=title or reference.get("title") or "Эталонный разбор",
        photo_path=stored_photo,
        status="recognized",
    )
    db.add(journal)
    db.flush()

    # Определяем тип каждой колонки (итоговая / обычная / зачёт).
    specs: list[dict[str, Any]] = []
    for c in reference.get("columns") or []:
        if isinstance(c, str):
            c = {"header_raw": c}
        is_final = bool(c.get("is_final", False))
        explicit_kind = c.get("kind")
        info = classify_column(c.get("header_raw") or c.get("topic") or "", is_red=is_final,
                               default_year=reference.get("year"), topic_raw=c.get("topic"))
        if explicit_kind == "credit":
            kind, col_is_final = "credit", False
        elif explicit_kind == "final" or is_final or (explicit_kind is None and info.is_final):
            kind, col_is_final = "final", True
        else:
            kind, col_is_final = "lesson", False
        specs.append({"kind": kind, "is_final": col_is_final})

    for s in reference.get("students") or []:
        raw = s.get("full_name_raw") or s.get("full_name") or ""
        student = get_or_create_student(db, group.id, number=s.get("number"), full_name_raw=raw)
        counts = _empty_counts()
        credit_values: list[int] = []
        cells = s.get("cells") or []
        for spec, cell_data in zip(specs, cells):
            values_override: Sequence[int] | None = None
            if isinstance(cell_data, dict):
                raw_text = str(cell_data.get("raw", cell_data.get("raw_text", "")) or "")
                if cell_data.get("values") is not None:
                    values_override = [int(v) for v in cell_data["values"]]
            else:
                raw_text = "" if cell_data is None else str(cell_data)
            parsed = normalize_cell(raw_text, is_final=bool(spec["is_final"]))
            values = list(values_override) if values_override is not None else list(parsed.values)
            if spec["kind"] == "credit":
                credit_values.extend(v for v in values if 1 <= int(v) <= 5)
                continue
            is_final = bool(spec["is_final"])
            _add_values(counts, values, is_final=is_final)
            if not values and parsed.reason == REASON_ABSENCE:
                _add_absence(counts, is_final=is_final)

        row = StudentResultRow(
            journal_id=journal.id, student_id=student.id, **counts,
        )
        n_credit, avg_credit = _credit_stats(credit_values)
        row.n_credit = n_credit
        row.avg_credit = avg_credit
        db.add(row)

    db.flush()
    recalc_journal(db, journal.id)
    return journal


# --------------------------------------------------------------------------- #
# Чтение: сетка для UI и отчёт
# --------------------------------------------------------------------------- #

def _counts_dict(row: StudentResultRow) -> dict[str, int]:
    return {k: int(getattr(row, k) or 0) for k in COUNT_FIELDS}


def _second_dict(row: StudentResultRow) -> dict[str, int] | None:
    if not row.second_json:
        return None
    try:
        data = json.loads(row.second_json)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    return {k: int(data.get(k, 0) or 0) for k in COUNT_FIELDS}


def _result_to_dict(res: StudentResultRow | StudentResult | None) -> dict[str, Any] | None:
    if res is None:
        return None
    if isinstance(res, StudentResultRow):
        counts = _counts_dict(res)
        return {
            **counts,
            "counts": counts,
            "second": _second_dict(res),
            "cnt2": res.cnt2, "cnt3": res.cnt3, "cnt4": res.cnt4, "cnt5": res.cnt5,
            "n_regular": res.n_regular,
            "avg_regular": None if res.avg_regular is None else float(res.avg_regular),
            "n_final": res.n_final,
            "avg_final": None if res.avg_final is None else float(res.avg_final),
            "n_credit": res.n_credit,
            "avg_credit": None if res.avg_credit is None else float(res.avg_credit),
            "final_score": None if res.final_score is None else float(res.final_score),
            "status": res.status,
            "no_final": res.n_final == 0,
        }
    d = res.as_dict()
    rc, fc = res.regular_counts, res.final_counts
    counts = {
        "reg2": rc.get(2, 0), "reg3": rc.get(3, 0), "reg4": rc.get(4, 0), "reg5": rc.get(5, 0),
        "reg_nb": res.regular_nb,
        "fin2": fc.get(2, 0), "fin3": fc.get(3, 0), "fin4": fc.get(4, 0), "fin5": fc.get(5, 0),
    }
    return {
        **counts,
        "counts": counts,
        "second": None,
        "cnt2": d["cnt2"], "cnt3": d["cnt3"], "cnt4": d["cnt4"], "cnt5": d["cnt5"],
        "n_regular": d["n_regular"], "avg_regular": d["avg_regular"],
        "n_final": d["n_final"], "avg_final": d["avg_final"],
        "n_credit": d["n_credit"], "avg_credit": d["avg_credit"],
        "final_score": d["final_score"], "status": d["status"], "no_final": d["no_final"],
    }


def _stored_warnings(journal: Journal) -> list[str]:
    """Предупреждения, сохранённые при распознавании (например, сбой модели ансамбля)."""
    if not journal.warnings_json:
        return []
    try:
        stored = json.loads(journal.warnings_json)
    except (ValueError, TypeError):
        return []
    if not isinstance(stored, list):
        return []
    return [str(w) for w in stored]


def _journal_warnings(rows: Sequence[StudentResultRow]) -> list[str]:
    warnings: list[str] = []
    if rows and all(r.n_final == 0 for r in rows) and any(r.n_regular for r in rows):
        warnings.append("Итоговые колонки не найдены — итог считается только по обычным оценкам.")
    no_final = sum(1 for r in rows if r.status == "no_final")
    if no_final:
        warnings.append(f"У {no_final} студент(ов) нет ни одной итоговой оценки (итог — по обычным).")
    no_data = sum(1 for r in rows if r.status == "no_data")
    if no_data:
        warnings.append(f"У {no_data} студент(ов) нет ни одной оценки.")
    return warnings


def build_grid(db: Session, journal_id: int) -> dict[str, Any]:
    """Таблица счётчиков «студент × количества оценок» для UI."""
    journal = db.get(Journal, journal_id)
    if journal is None:
        raise ValueError(f"Журнал {journal_id} не найден")

    results = {
        r.student_id: r
        for r in db.scalars(select(StudentResultRow).where(StudentResultRow.journal_id == journal_id))
    }
    student_ids = sorted(results)
    students = {
        s.id: s for s in db.scalars(select(Student).where(Student.id.in_(student_ids)))
    } if student_ids else {}

    ordered_students = sorted(
        students.values(), key=lambda s: (s.number is None, s.number or 0, s.full_name)
    )
    out_students = []
    discrepancy_count = 0
    for s in ordered_students:
        r = results.get(s.id)
        d = _result_to_dict(r)
        counts = _counts_dict(r) if r is not None else _empty_counts()
        second = d.get("second") if d else None
        if second and any(second.get(k, 0) != counts.get(k, 0) for k in COUNT_FIELDS):
            discrepancy_count += 1
        out_students.append({
            "id": s.id, "number": s.number, "full_name": s.full_name,
            "counts": counts,
            "second": second,
            "result": d,
        })

    warnings = _stored_warnings(journal)
    if discrepancy_count:
        warnings.append(
            f"Проверочная модель дала другие количества оценок у {discrepancy_count} студент(ов) — "
            "расхождения подсвечены на счётчиках."
        )
    warnings.extend(_journal_warnings(list(results.values())))
    # Предупреждение о нераспознанных данных — только после попытки распознавания,
    # а не сразу после загрузки фото.
    if journal.status in ("recognized", "failed") and not ordered_students:
        warnings.insert(
            0,
            "Данные не распознаны: OCR не вернул ни студентов, ни оценок. "
            "Попробуйте распознать фото ещё раз или загрузите ручной разбор.",
        )
    return {
        "journal": _journal_dict(journal),
        "students": out_students,
        "discrepancy_count": discrepancy_count,
        "warnings": warnings,
    }


def _journal_dict(j: Journal) -> dict[str, Any]:
    from app.pipeline import get_recognition_progress

    group_name = j.group.name if j.group is not None else None
    return {
        "id": j.id, "group_id": j.group_id, "group": group_name, "title": j.title,
        "status": j.status,
        "photo_path": j.photo_path,
        "has_photo": resolve_photo(j.photo_path) is not None,
        "uploaded_at": j.uploaded_at.isoformat() if j.uploaded_at else None,
        "progress": get_recognition_progress(j.id),
    }


def build_report(db: Session, journal_id: int) -> dict[str, Any]:
    """Итоговая таблица (счётчики + средние + итог) для экспорта и сравнения."""
    journal = db.get(Journal, journal_id)
    if journal is None:
        raise ValueError(f"Журнал {journal_id} не найден")

    results = {
        r.student_id: r
        for r in db.scalars(select(StudentResultRow).where(StudentResultRow.journal_id == journal_id))
    }
    student_ids = sorted(results)
    students = {
        s.id: s for s in db.scalars(select(Student).where(Student.id.in_(student_ids)))
    } if student_ids else {}

    ordered = sorted(students.values(), key=lambda s: (s.number is None, s.number or 0, s.full_name))
    rows_out: list[dict[str, Any]] = []
    for s in ordered:
        r = results.get(s.id)
        if r is None:
            res = compute_from_counts({}, {})
            d = _result_to_dict(res)
        else:
            d = _result_to_dict(r)
        assert d is not None
        d["status_label"] = GRADE_STATUS_LABELS.get(d["status"], d["status"])
        d["itog"] = d["final_score"]
        rows_out.append({"student_id": s.id, "number": s.number, "full_name": s.full_name, **d})

    return {
        "journal": _journal_dict(journal),
        "generated_at": _now().isoformat(),
        "rows": rows_out,
        "warnings": _stored_warnings(journal) + _journal_warnings(list(results.values())),
    }


def student_result(db: Session, student_id: int, journal_id: int | None = None) -> dict[str, Any] | None:
    """Результат студента (по последнему журналу, если journal_id не задан)."""
    q = select(StudentResultRow).where(StudentResultRow.student_id == student_id)
    if journal_id is not None:
        q = q.where(StudentResultRow.journal_id == journal_id)
    row = db.scalars(q.order_by(StudentResultRow.id.desc()).limit(1)).first()
    if row is None:
        return None
    student = db.get(Student, student_id)
    d = _result_to_dict(row)
    assert d is not None
    return {
        "student_id": student_id,
        "journal_id": row.journal_id,
        "full_name": student.full_name if student else None,
        "number": student.number if student else None,
        **d,
    }
