"""Сервисный слой: загрузка журналов, сохранение OCR-результата, правки, пересчёт, отчёты."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.calc import StudentResult, compute_student
from app.config import Settings, get_settings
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
    """Найти студента в группе (по номеру, иначе по ФИО) или создать нового."""
    raw = (full_name_raw or "").strip()
    name = clean_full_name(raw)
    number_from_raw, _ = parse_student_header(raw)
    number = number if number is not None else number_from_raw

    student: Student | None = None
    if number is not None:
        student = db.scalar(select(Student).where(Student.group_id == group_id, Student.number == number))
    if student is None and name:
        student = db.scalar(select(Student).where(Student.group_id == group_id, Student.full_name == name))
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
    """Убрать студента из журнала: удалить его ячейки, оценки и итоги, пересчитать журнал.

    Нужно, когда строка была ошибочно распознана как студент. Если запись студента
    больше нигде не используется (нет ячеек/оценок/итогов ни в одном журнале),
    она удаляется из группы, чтобы не мешала следующему распознаванию.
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
    """Удалить журнал вместе с колонками, ячейками, оценками и итогами.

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
# Загрузка OCR-результата
# --------------------------------------------------------------------------- #

def clear_journal_content(db: Session, journal_id: int) -> None:
    """Удалить ячейки/оценки/колонки/результаты журнала (для повторного распознавания)."""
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


def _assign_lesson_numbers(col_specs: dict[int, dict[str, Any]]) -> None:
    """Проставить ``lesson_no`` в ``col_specs``: соседние колонки-занятия группируются в пары.

    Одно занятие в журнале занимает 1–2 узких столбца. Поэтому подряд идущие колонки
    ``kind == "lesson"`` разбиваются на пары: (0,1) -> 0, (2,3) -> 1 и т.д.
    Если у пары остался один столбец — это тоже допустимо. Итоговые и зачётные
    колонки разрывают группу и ``lesson_no`` не получают (``None``).
    """
    lesson_no = 0
    run: list[int] = []

    def flush() -> None:
        nonlocal lesson_no
        for i, idx in enumerate(run):
            col_specs[idx]["lesson_no"] = lesson_no + i // 2
        if run:
            lesson_no += (len(run) + 1) // 2
        run.clear()

    for col_idx in sorted(col_specs):
        if col_specs[col_idx]["kind"] == "lesson":
            run.append(col_idx)
        else:
            flush()
            col_specs[col_idx]["lesson_no"] = None
    flush()


def load_ocr_result(
    db: Session,
    journal: Journal,
    ocr: OcrResult,
    *,
    layout: Any | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Сохранить результат OCR в БД: колонки, студенты, ячейки, оценки; затем пересчёт.

    Возвращает статистику ``{"columns": n, "students": n, "cells": n, "grades": n, "warnings": [...]}``.
    """
    settings = settings or get_settings()
    year = _journal_year(journal)
    warnings: list[str] = []

    clear_journal_content(db, journal.id)

    # ---- колонки ---------------------------------------------------------
    col_specs: dict[int, dict[str, Any]] = {}
    for c in ocr.columns:
        is_final = bool(c.is_final)
        if layout is not None and hasattr(layout, "column_is_final"):
            try:
                is_final = is_final or bool(layout.column_is_final(c.col_idx))
            except Exception:  # pragma: no cover - защита от нестандартного layout
                pass
        info = classify_column(c.header_raw or c.topic or "", is_red=is_final, default_year=year,
                               topic_raw=c.topic or None)
        col_specs[c.col_idx] = {
            "header_raw": c.header_raw or (c.topic or f"Колонка {c.col_idx + 1}"),
            "topic": info.topic or c.topic or None,
            "date": info.date,
            "is_final": bool(is_final or info.is_final),
            "kind": "final" if (is_final or info.is_final) else "lesson",
        }
    # Ячейки могут ссылаться на колонки, которых нет в ocr.columns.
    for cell in ocr.cells:
        if cell.col_idx not in col_specs:
            is_final = bool(cell.is_final)
            if layout is not None and hasattr(layout, "column_is_final"):
                try:
                    is_final = is_final or bool(layout.column_is_final(cell.col_idx))
                except Exception:  # pragma: no cover
                    pass
            col_specs[cell.col_idx] = {
                "header_raw": f"Колонка {cell.col_idx + 1}",
                "topic": None,
                "date": None,
                "is_final": is_final,
                "kind": "final" if is_final else "lesson",
            }
    if not col_specs and layout is not None and getattr(layout, "n_cols", 0):
        # OCR не вернул колонок — берём геометрию из OpenCV-сетки.
        for i in range(layout.n_cols):
            is_final = bool(layout.column_is_final(i))
            col_specs[i] = {
                "header_raw": f"Колонка {i + 1}", "topic": None, "date": None,
                "is_final": is_final, "kind": "final" if is_final else "lesson",
            }

    _assign_lesson_numbers(col_specs)

    columns: dict[int, JournalColumn] = {}
    for col_idx in sorted(col_specs):
        spec = col_specs[col_idx]
        col = JournalColumn(
            journal_id=journal.id, col_idx=col_idx, header_raw=spec["header_raw"][:512],
            date=spec["date"], topic=(spec["topic"][:512] if spec["topic"] else None),
            is_final=spec["is_final"], kind=spec["kind"], lesson_no=spec["lesson_no"],
        )
        db.add(col)
        db.flush()
        columns[col_idx] = col

    if columns and not any(c.is_final for c in columns.values()):
        warnings.append("Итоговые колонки не найдены (ни по цвету, ни по шапке) — итог считается только по обычным оценкам.")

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

    # ---- ячейки и оценки -------------------------------------------------
    ensemble = ocr.raw.get("ensemble") if isinstance(ocr.raw, dict) else None
    ocr_cells = {(c.row_idx, c.col_idx): c for c in ocr.cells}
    n_cells = n_grades = n_conflicts = 0
    for row_idx, student in sorted(students_by_row.items()):
        for col_idx, col in sorted(columns.items()):
            oc = ocr_cells.get((row_idx, col_idx))
            raw_text = (oc.raw_text if oc is not None else "") or ""
            ocr_conf = oc.confidence if oc is not None else None
            is_final = bool(col.is_final or (oc is not None and oc.is_final))
            parsed = normalize_cell(
                raw_text, is_final=is_final, ocr_confidence=ocr_conf,
                min_confidence=settings.ocr_min_confidence,
            )
            bbox = oc.bbox if oc is not None and oc.bbox else None
            conflict = bool(oc is not None and oc.conflict and oc.candidates)
            candidates = oc.candidates if conflict and oc is not None else None
            if conflict:
                n_conflicts += 1
            cell = JournalCell(
                journal_id=journal.id, student_id=student.id, column_id=col.id,
                row_idx=row_idx, col_idx=col_idx,
                bbox_x=bbox[0] if bbox else None, bbox_y=bbox[1] if bbox else None,
                bbox_w=bbox[2] if bbox else None, bbox_h=bbox[3] if bbox else None,
                raw_text=raw_text,
                confidence=parsed.confidence if (oc is not None or raw_text) else None,
                is_final=is_final,
                needs_review=bool(parsed.needs_review or conflict) if (oc is not None or raw_text) else False,
                candidates_json=json.dumps(candidates, ensure_ascii=False) if candidates else None,
            )
            db.add(cell)
            db.flush()
            n_cells += 1
            for value in parsed.values:
                db.add(Grade(
                    cell_id=cell.id, student_id=student.id, journal_id=journal.id,
                    column_id=col.id, value=value, is_final=is_final, source="ocr",
                ))
                n_grades += 1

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
            f"Проверочная модель предложила другой вариант в {n_conflicts} ячейк(ах) — они подсвечены, "
            f"подтвердите или отклоните предложение под ячейкой."
        )

    db.flush()
    recalc_journal(db, journal.id)
    return {
        "columns": len(columns), "students": len(students_by_row), "cells": n_cells,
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
    """Загрузить ручной эталон (JSON) в БД как журнал с оценками source='manual'."""
    if not isinstance(reference, dict):
        reference = json.loads(Path(reference).read_text(encoding="utf-8"))

    group = get_or_create_group(db, group_name or reference.get("group") or "Без группы")
    journal = Journal(
        group_id=group.id,
        title=title or reference.get("title") or "Эталонный разбор",
        photo_path=photo_path or reference.get("photo"),
        status="recognized",
    )
    db.add(journal)
    db.flush()

    columns: list[JournalColumn] = []
    lesson_no = 0
    for i, c in enumerate(reference.get("columns") or []):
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
        if kind == "lesson":
            col_lesson_no: int | None = c.get("lesson_no", lesson_no)
            lesson_no = col_lesson_no + 1
        else:
            col_lesson_no = None
        col = JournalColumn(
            journal_id=journal.id, col_idx=i,
            header_raw=(c.get("header_raw") or f"Колонка {i + 1}")[:512],
            date=info.date, topic=(c.get("topic") or info.topic or None),
            is_final=col_is_final, kind=kind, lesson_no=col_lesson_no,
        )
        db.add(col)
        db.flush()
        columns.append(col)

    now = _now()
    for s in reference.get("students") or []:
        raw = s.get("full_name_raw") or s.get("full_name") or ""
        student = get_or_create_student(db, group.id, number=s.get("number"), full_name_raw=raw)
        cells = s.get("cells") or []
        for col, cell_data in zip(columns, cells):
            values_override: Sequence[int] | None = None
            if isinstance(cell_data, dict):
                raw_text = str(cell_data.get("raw", cell_data.get("raw_text", "")) or "")
                if cell_data.get("values") is not None:
                    values_override = [int(v) for v in cell_data["values"]]
            else:
                raw_text = "" if cell_data is None else str(cell_data)
            parsed = normalize_cell(raw_text, is_final=col.is_final)
            values = list(values_override) if values_override is not None else list(parsed.values)
            cell = JournalCell(
                journal_id=journal.id, student_id=student.id, column_id=col.id,
                row_idx=0, col_idx=col.col_idx, raw_text=raw_text,
                confidence=1.0, is_final=bool(col.is_final), needs_review=False,
                reviewed_by="reference", reviewed_at=now,
            )
            db.add(cell)
            db.flush()
            for v in values:
                db.add(Grade(
                    cell_id=cell.id, student_id=student.id, journal_id=journal.id,
                    column_id=col.id, value=v, is_final=bool(col.is_final), source="manual",
                ))

    db.flush()
    recalc_journal(db, journal.id)
    return journal


# --------------------------------------------------------------------------- #
# Пересчёт
# --------------------------------------------------------------------------- #

def _grades_by_student(
    db: Session, journal_id: int
) -> dict[int, tuple[list[int], list[int], list[int]]]:
    """Оценки студента по журналу: (обычные, итоговые, зачёты).

    Тип колонки берётся из ``journal_columns.kind`` (зачёт не входит в обычные/итоговые).
    """
    rows = db.execute(
        select(Grade.student_id, Grade.value, Grade.is_final, JournalColumn.kind)
        .select_from(Grade)
        .outerjoin(JournalColumn, Grade.column_id == JournalColumn.id)
        .where(Grade.journal_id == journal_id)
    ).all()
    acc: dict[int, tuple[list[int], list[int], list[int]]] = defaultdict(lambda: ([], [], []))
    for student_id, value, is_final, kind in rows:
        if kind == "credit":
            acc[student_id][2].append(int(value))
        elif is_final:
            acc[student_id][1].append(int(value))
        else:
            acc[student_id][0].append(int(value))
    return acc


def recalc_journal(
    db: Session,
    journal_id: int,
    *,
    count_finals_in_histogram: bool = True,
) -> list[StudentResultRow]:
    """Пересчитать ``student_results`` по таблице ``grades`` (источник истины)."""
    journal = db.get(Journal, journal_id)
    if journal is None:
        raise ValueError(f"Журнал {journal_id} не найден")

    student_ids = set(db.scalars(select(JournalCell.student_id).where(JournalCell.journal_id == journal_id)))
    student_ids |= set(db.scalars(select(Grade.student_id).where(Grade.journal_id == journal_id)))
    # Студенты, у которых были результаты, но не осталось ни ячеек, ни оценок, тоже пересчитываются в no_data.
    student_ids |= set(db.scalars(select(StudentResultRow.student_id).where(StudentResultRow.journal_id == journal_id)))

    grades = _grades_by_student(db, journal_id)
    existing = {
        r.student_id: r
        for r in db.scalars(select(StudentResultRow).where(StudentResultRow.journal_id == journal_id))
    }

    out: list[StudentResultRow] = []
    for student_id in sorted(student_ids):
        regular, final, credit = grades.get(student_id, ([], [], []))
        res: StudentResult = compute_student(
            regular, final, credit_grades=credit,
            count_finals_in_histogram=count_finals_in_histogram,
        )
        row = existing.get(student_id)
        if row is None:
            row = StudentResultRow(journal_id=journal_id, student_id=student_id)
            db.add(row)
        row.cnt2, row.cnt3, row.cnt4, row.cnt5 = res.cnt2, res.cnt3, res.cnt4, res.cnt5
        row.n_regular = res.n_regular
        row.avg_regular = res.avg_regular
        row.n_final = res.n_final
        row.avg_final = res.avg_final
        row.n_credit = res.n_credit
        row.avg_credit = res.avg_credit
        row.final_score = res.final_score
        row.status = res.status
        out.append(row)

    db.flush()
    return out


# --------------------------------------------------------------------------- #
# Ручная правка ячейки
# --------------------------------------------------------------------------- #

def apply_cell_edit(
    db: Session,
    cell_id: int,
    *,
    raw_text: str | None = None,
    values: Iterable[int] | None = None,
    reviewed_by: str = "ui",
    dismiss: bool = False,
) -> JournalCell:
    """Ручная правка ячейки: заменить оценки, пометить проверенной, пересчитать журнал.

    ``values`` (если передан) имеет приоритет над разбором ``raw_text``.
    ``dismiss=True`` отклоняет предложение проверочной модели: оценки ведущей
    модели не меняются, ячейка считается проверенной.
    """
    cell = db.get(JournalCell, cell_id)
    if cell is None:
        raise ValueError(f"Ячейка {cell_id} не найдена")

    if dismiss:
        cell.needs_review = False
        cell.candidates_json = None
        cell.reviewed_by = reviewed_by
        cell.reviewed_at = _now()
        db.flush()
        return cell

    if raw_text is not None:
        cell.raw_text = str(raw_text)
    elif values is not None:
        cell.raw_text = " ".join(str(v) for v in values)

    new_values: list[int]
    if values is not None:
        lo, hi = (2, 5) if cell.is_final else (1, 5)
        new_values = []
        for v in values:
            iv = int(v)
            if not (lo <= iv <= hi):
                raise ValueError(f"Недопустимая оценка {iv} (для этой колонки допустимо {lo}..{hi})")
            new_values.append(iv)
    else:
        parsed = normalize_cell(cell.raw_text or "", is_final=cell.is_final, min_confidence=0.0)
        new_values = list(parsed.values)

    db.execute(delete(Grade).where(Grade.cell_id == cell.id))
    for v in new_values:
        db.add(Grade(
            cell_id=cell.id, student_id=cell.student_id, journal_id=cell.journal_id,
            column_id=cell.column_id, value=v, is_final=bool(cell.is_final), source="manual",
        ))
    cell.needs_review = False
    cell.candidates_json = None  # спорная ячейка разрешена пользователем
    cell.reviewed_by = reviewed_by
    cell.reviewed_at = _now()
    cell.confidence = 1.0
    db.flush()
    recalc_journal(db, cell.journal_id)
    db.flush()
    return cell


# --------------------------------------------------------------------------- #
# Итоговость колонки (ручная отметка занятия как итогового)
# --------------------------------------------------------------------------- #

def set_column_kind(db: Session, column_id: int, kind: str) -> tuple[JournalColumn, int]:
    """Сменить тип колонки: ``lesson`` (занятие), ``final`` (итоговая) или ``credit`` (зачёт).

    Признак ``is_final`` синхронно проставляется колонке, её ячейкам и оценкам;
    тип ``credit`` в расчёте идёт отдельной средней и прибавляется к итогу.
    Возвращает ``(колонка, сколько оценок «1» в итоговой колонке не учитывается)``.
    """
    if kind not in ("lesson", "final", "credit"):
        raise ValueError(f"Неизвестный тип колонки: {kind}")
    col = db.get(JournalColumn, column_id)
    if col is None:
        raise ValueError(f"Колонка {column_id} не найдена")

    flag = kind == "final"
    col.is_final = flag
    col.kind = kind
    if kind != "lesson":
        col.lesson_no = None
    db.execute(
        update(JournalCell).where(JournalCell.column_id == column_id).values(is_final=flag)
    )
    db.execute(
        update(Grade).where(Grade.column_id == column_id).values(is_final=flag)
    )
    db.flush()
    if kind == "lesson":
        # Вернули в занятия (или убираем из занятия): номер по позиции среди колонок.
        _renumber_lessons(list(db.scalars(
            select(JournalColumn)
            .where(JournalColumn.journal_id == col.journal_id)
            .order_by(JournalColumn.col_idx, JournalColumn.id)
        )))
        db.flush()
    ignored_ones = 0
    if flag:
        ignored_ones = int(db.scalar(
            select(func.count()).select_from(Grade).where(
                Grade.column_id == column_id, Grade.value < 2
            )
        ) or 0)
    recalc_journal(db, col.journal_id)
    db.flush()
    return col, ignored_ones


def set_column_final(db: Session, column_id: int, is_final: bool) -> tuple[JournalColumn, int]:
    """Совместимость: ``True`` -> итоговая, ``False`` -> занятие."""
    return set_column_kind(db, column_id, "final" if is_final else "lesson")


# --------------------------------------------------------------------------- #
# Добавление и удаление колонок
# --------------------------------------------------------------------------- #

_COLUMN_PREFIXES = {"lesson": "Занятие", "final": "Итоговая", "credit": "Зачёт"}


def _reindex_columns(db: Session, journal_id: int) -> list[JournalColumn]:
    """Перенумеровать колонки журнала 0..n-1 (двухфазно, чтобы не нарушить уникальность)."""
    cols = list(db.scalars(
        select(JournalColumn)
        .where(JournalColumn.journal_id == journal_id)
        .order_by(JournalColumn.col_idx, JournalColumn.id)
    ))
    for i, col in enumerate(cols):
        col.col_idx = -(i + 1)
    db.flush()
    for i, col in enumerate(cols):
        col.col_idx = i
    db.flush()
    for col in cols:
        db.execute(
            update(JournalCell).where(JournalCell.column_id == col.id).values(col_idx=col.col_idx)
        )
    _renumber_lessons(cols)
    db.flush()
    return cols


def _renumber_lessons(cols: Sequence[JournalColumn]) -> None:
    """Перенумеровать занятия 0..k-1 в порядке колонок.

    Соседние колонки одного занятия (одинаковый ``lesson_no``) сохраняют общий номер;
    колонка-занятие без номера (``None``) образует новое занятие; итоговые и зачётные
    колонки номер не получают. Заголовки вида «Занятие N» обновляются под новый номер.
    """
    next_no = 0
    prev_old: int | None = None
    prev_new: int | None = None
    prev_is_lesson = False
    for col in cols:
        if col.kind != "lesson":
            col.lesson_no = None
            prev_is_lesson = False
            prev_old = prev_new = None
            continue
        old = col.lesson_no
        if prev_is_lesson and old is not None and old == prev_old:
            new = prev_new
        else:
            new = next_no
            next_no += 1
        col.lesson_no = new
        if old is not None and col.header_raw == f"{_COLUMN_PREFIXES['lesson']} {old + 1}":
            col.header_raw = f"{_COLUMN_PREFIXES['lesson']} {new + 1}"
        prev_old, prev_new, prev_is_lesson = old, new, True


def add_column(
    db: Session,
    journal_id: int,
    *,
    kind: str = "lesson",
    header_raw: str | None = None,
) -> JournalColumn:
    """Добавить колонку в конец журнала и пустые ячейки для всех его студентов."""
    if kind not in _COLUMN_PREFIXES:
        raise ValueError(f"Неизвестный тип колонки: {kind}")
    journal = db.get(Journal, journal_id)
    if journal is None:
        raise ValueError(f"Журнал {journal_id} не найден")

    existing = list(db.scalars(select(JournalColumn).where(JournalColumn.journal_id == journal_id)))
    next_idx = max((c.col_idx for c in existing), default=-1) + 1
    if kind == "lesson":
        lesson_no: int | None = max((c.lesson_no for c in existing if c.lesson_no is not None), default=-1) + 1
        default_header = f"{_COLUMN_PREFIXES['lesson']} {lesson_no + 1}"
    else:
        lesson_no = None
        same_kind = sum(1 for c in existing if c.kind == kind)
        default_header = f"{_COLUMN_PREFIXES[kind]} {same_kind + 1}"
    header = (header_raw or "").strip() or default_header
    flag = kind == "final"

    col = JournalColumn(
        journal_id=journal_id, col_idx=next_idx, header_raw=header[:512],
        is_final=flag, kind=kind, lesson_no=lesson_no,
    )
    db.add(col)
    db.flush()

    student_ids = set(db.scalars(select(JournalCell.student_id).where(JournalCell.journal_id == journal_id)))
    student_ids |= set(db.scalars(
        select(StudentResultRow.student_id).where(StudentResultRow.journal_id == journal_id)
    ))
    for student_id in sorted(student_ids):
        db.add(JournalCell(
            journal_id=journal_id, student_id=student_id, column_id=col.id,
            row_idx=0, col_idx=next_idx, raw_text="", is_final=flag, needs_review=False,
        ))
    db.flush()
    recalc_journal(db, journal_id)
    db.flush()
    return col


def remove_column(db: Session, column_id: int) -> dict[str, Any]:
    """Удалить колонку журнала вместе с её ячейками и оценками, пересчитать итоги."""
    col = db.get(JournalColumn, column_id)
    if col is None:
        raise ValueError(f"Колонка {column_id} не найдена")
    journal_id = col.journal_id
    header = col.header_raw

    n_grades = int(db.execute(
        delete(Grade).where(Grade.column_id == column_id)
    ).rowcount or 0)
    n_cells = int(db.execute(
        delete(JournalCell).where(JournalCell.column_id == column_id)
    ).rowcount or 0)
    db.execute(delete(JournalColumn).where(JournalColumn.id == column_id))
    db.flush()

    cols = _reindex_columns(db, journal_id)
    recalc_journal(db, journal_id)
    db.flush()
    return {
        "journal_id": journal_id,
        "column_id": column_id,
        "header_raw": header,
        "cells": n_cells,
        "grades": n_grades,
        "columns": len(cols),
    }


# --------------------------------------------------------------------------- #
# Чтение: сетка для UI и отчёт
# --------------------------------------------------------------------------- #

def _result_to_dict(res: StudentResultRow | StudentResult | None) -> dict[str, Any] | None:
    if res is None:
        return None
    if isinstance(res, StudentResultRow):
        return {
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
    return {
        "cnt2": d["cnt2"], "cnt3": d["cnt3"], "cnt4": d["cnt4"], "cnt5": d["cnt5"],
        "n_regular": d["n_regular"], "avg_regular": d["avg_regular"],
        "n_final": d["n_final"], "avg_final": d["avg_final"],
        "n_credit": d["n_credit"], "avg_credit": d["avg_credit"],
        "final_score": d["final_score"], "status": d["status"], "no_final": d["no_final"],
    }


def _journal_warnings(columns: Sequence[JournalColumn], rows: Sequence[StudentResultRow]) -> list[str]:
    warnings: list[str] = []
    if columns and not any(c.is_final for c in columns):
        warnings.append("Итоговые колонки не найдены — итог считается только по обычным оценкам.")
    no_final = sum(1 for r in rows if r.status == "no_final")
    if no_final:
        warnings.append(f"У {no_final} студент(ов) нет ни одной итоговой оценки (итог — по обычным).")
    no_data = sum(1 for r in rows if r.status == "no_data")
    if no_data:
        warnings.append(f"У {no_data} студент(ов) нет ни одной оценки.")
    return warnings


def build_grid(db: Session, journal_id: int) -> dict[str, Any]:
    """Таблица «студент × колонка» для UI проверки."""
    journal = db.get(Journal, journal_id)
    if journal is None:
        raise ValueError(f"Журнал {journal_id} не найден")

    columns = list(db.scalars(
        select(JournalColumn).where(JournalColumn.journal_id == journal_id).order_by(JournalColumn.col_idx)
    ))
    results = {
        r.student_id: r
        for r in db.scalars(select(StudentResultRow).where(StudentResultRow.journal_id == journal_id))
    }
    student_ids = sorted(
        set(db.scalars(select(JournalCell.student_id).where(JournalCell.journal_id == journal_id)))
        | set(results)
    )
    students = {
        s.id: s for s in db.scalars(select(Student).where(Student.id.in_(student_ids)))
    } if student_ids else {}

    grades_rows = db.execute(
        select(Grade.cell_id, Grade.value).where(Grade.journal_id == journal_id)
    ).all()
    grades_by_cell: dict[int, list[int]] = defaultdict(list)
    for cell_id, value in grades_rows:
        grades_by_cell[cell_id].append(int(value))

    cells = list(db.scalars(select(JournalCell).where(JournalCell.journal_id == journal_id)))
    cells_by_student: dict[int, dict[int, JournalCell]] = defaultdict(dict)
    for c in cells:
        cells_by_student[c.student_id][c.column_id] = c

    ordered_students = sorted(
        students.values(), key=lambda s: (s.number is None, s.number or 0, s.full_name)
    )
    out_students = []
    needs_review_total = 0
    conflict_total = 0
    for s in ordered_students:
        out_cells = []
        absence_cols: list[int] = []
        for col in columns:
            c = cells_by_student.get(s.id, {}).get(col.id)
            values = sorted(grades_by_cell.get(c.id, [])) if c else []
            raw_text = (c.raw_text if c else "") or ""
            needs = bool(c.needs_review) if c else False
            needs_review_total += int(needs)
            candidates: list[dict[str, Any]] = []
            if c is not None and c.candidates_json:
                try:
                    parsed_cands = json.loads(c.candidates_json)
                    if isinstance(parsed_cands, list):
                        candidates = parsed_cands
                except ValueError:
                    candidates = []
            conflict = bool(candidates)
            conflict_total += int(conflict)
            # «нб» (и другие маркеры отсутствия) в ячейке без оценок.
            is_absence = False
            if c is not None and not values and raw_text.strip():
                parsed = normalize_cell(raw_text, is_final=bool(col.is_final), min_confidence=0.0)
                is_absence = parsed.reason == REASON_ABSENCE
                if is_absence:
                    absence_cols.append(col.col_idx + 1)
            out_cells.append({
                "id": c.id if c else None,
                "column_id": col.id,
                "col_idx": col.col_idx,
                "raw_text": raw_text,
                "confidence": (round(c.confidence, 3) if c and c.confidence is not None else None),
                "needs_review": needs,
                "conflict": conflict,
                "candidates": candidates,
                "is_final": bool(col.is_final),
                "kind": col.kind,
                "lesson_no": col.lesson_no,
                "is_absence": is_absence,
                "values": values,
                "bbox": [c.bbox_x, c.bbox_y, c.bbox_w, c.bbox_h] if c and c.bbox_x is not None else None,
                "reviewed_by": c.reviewed_by if c else None,
            })
        out_students.append({
            "id": s.id, "number": s.number, "full_name": s.full_name,
            "cells": out_cells, "result": _result_to_dict(results.get(s.id)),
            "absence_count": len(absence_cols), "absence_cols": absence_cols,
        })

    result_rows = [results[sid] for sid in results]
    warnings: list[str] = []
    if journal.warnings_json:
        try:
            stored = json.loads(journal.warnings_json)
            if isinstance(stored, list):
                warnings.extend(str(w) for w in stored)
        except ValueError:
            pass
    if conflict_total:
        warnings.append(
            f"Проверочная модель предложила другой вариант в {conflict_total} ячейк(ах) — они подсвечены оранжевым, "
            "подтвердите или отклоните предложение под ячейкой."
        )
    warnings.extend(_journal_warnings(columns, result_rows))
    # Предупреждение о нераспознанных данных — только после попытки распознавания,
    # а не сразу после загрузки фото.
    if journal.status in ("recognized", "failed") and not columns and not ordered_students:
        warnings.insert(
            0,
            "Данные не распознаны: OCR не вернул ни студентов, ни колонок. "
            "Попробуйте распознать фото ещё раз или загрузите ручной разбор.",
        )
    return {
        "journal": _journal_dict(journal),
        "columns": [_column_dict(c) for c in columns],
        "students": out_students,
        "needs_review_count": needs_review_total,
        "conflict_count": conflict_total,
        "warnings": warnings,
    }


def _journal_dict(j: Journal) -> dict[str, Any]:
    from app.pipeline import get_recognition_progress

    group_name = j.group.name if j.group is not None else None
    return {
        "id": j.id, "group_id": j.group_id, "group": group_name, "title": j.title,
        "status": j.status,
        "photo_path": j.photo_path,
        "uploaded_at": j.uploaded_at.isoformat() if j.uploaded_at else None,
        "progress": get_recognition_progress(j.id),
    }


def _column_dict(c: JournalColumn) -> dict[str, Any]:
    return {
        "id": c.id, "col_idx": c.col_idx, "header_raw": c.header_raw,
        "date": c.date.isoformat() if c.date else None,
        "topic": c.topic, "is_final": bool(c.is_final), "kind": c.kind,
        "lesson_no": c.lesson_no,
    }


def build_report(db: Session, journal_id: int) -> dict[str, Any]:
    """Итоговая таблица для экспорта и сравнения с эталоном."""
    journal = db.get(Journal, journal_id)
    if journal is None:
        raise ValueError(f"Журнал {journal_id} не найден")

    columns = list(db.scalars(
        select(JournalColumn).where(JournalColumn.journal_id == journal_id).order_by(JournalColumn.col_idx)
    ))
    results = {
        r.student_id: r
        for r in db.scalars(select(StudentResultRow).where(StudentResultRow.journal_id == journal_id))
    }
    student_ids = sorted(set(results) | set(
        db.scalars(select(JournalCell.student_id).where(JournalCell.journal_id == journal_id))
    ))
    students = {
        s.id: s for s in db.scalars(select(Student).where(Student.id.in_(student_ids)))
    } if student_ids else {}

    grade_rows = db.execute(
        select(Grade.student_id, Grade.value, Grade.is_final, JournalColumn.kind)
        .select_from(Grade)
        .outerjoin(JournalColumn, Grade.column_id == JournalColumn.id)
        .where(Grade.journal_id == journal_id)
    ).all()
    grades_by_student: dict[int, tuple[list[int], list[int], list[int]]] = defaultdict(lambda: ([], [], []))
    for sid, value, is_final, kind in grade_rows:
        if kind == "credit":
            grades_by_student[sid][2].append(int(value))
        elif is_final:
            grades_by_student[sid][1].append(int(value))
        else:
            grades_by_student[sid][0].append(int(value))

    ordered = sorted(students.values(), key=lambda s: (s.number is None, s.number or 0, s.full_name))
    rows_out: list[dict[str, Any]] = []
    for s in ordered:
        r = results.get(s.id)
        regular, final, credit = grades_by_student.get(s.id, ([], [], []))
        if r is None:
            # На всякий случай считаем «на лету», если материализация отстала.
            res = compute_student(regular, final, credit_grades=credit)
            rdict = _result_to_dict(res)
            assert rdict is not None
            rdict["status_label"] = GRADE_STATUS_LABELS.get(rdict["status"], rdict["status"])
            rdict["regular_grades"] = sorted(regular)
            rdict["final_grades"] = sorted(final)
            rdict["credit_grades"] = sorted(credit)
            rows_out.append({"student_id": s.id, "number": s.number, "full_name": s.full_name, **rdict})
            continue
        d = _result_to_dict(r)
        assert d is not None
        d["status_label"] = GRADE_STATUS_LABELS.get(d["status"], d["status"])
        d["itog"] = d["final_score"]
        d["regular_grades"] = sorted(regular)
        d["final_grades"] = sorted(final)
        d["credit_grades"] = sorted(credit)
        rows_out.append({"student_id": s.id, "number": s.number, "full_name": s.full_name, **d})

    return {
        "journal": _journal_dict(journal),
        "generated_at": _now().isoformat(),
        "columns": [_column_dict(c) for c in columns],
        "rows": rows_out,
        "warnings": _journal_warnings(columns, list(results.values())),
        "needs_review_count": int(db.scalar(
            select(func.count()).select_from(JournalCell).where(
                JournalCell.journal_id == journal_id, JournalCell.needs_review.is_(True)
            )
        ) or 0),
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
