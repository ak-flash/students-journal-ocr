"""Тесты сервисного слоя: счётчики оценок из эталона/OCR, правки, пересчёт, отчёты, сравнение."""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from app.db import Grade, JournalCell, StudentResultRow
from app.export import compare_reports, report_to_csv, report_to_json, report_to_xlsx
from app.imaging import uniform_layout
from app.ocr.base import OcrCell, OcrColumn, OcrResult, OcrStudent
from app.services import (
    build_grid,
    build_report,
    load_ocr_result,
    load_reference,
    recalc_journal,
    remove_student_from_journal,
    set_student_counts,
)

REF_PATH = Path(__file__).resolve().parent.parent / "fixtures" / "reference_311.json"


@pytest.fixture()
def reference_journal(db_session):
    ref = json.loads(REF_PATH.read_text(encoding="utf-8"))
    journal = load_reference(db_session, ref)
    db_session.commit()
    return journal


def _report_by_number(report):
    return {r["number"]: r for r in report["rows"]}


def test_reference_loads_all_students_as_counts(db_session, reference_journal):
    report = build_report(db_session, reference_journal.id)
    assert len(report["rows"]) == 12
    # матрица оценок по занятиям больше не хранится и не отдаётся
    assert "columns" not in report
    assert db_session.query(StudentResultRow).count() == 12
    assert db_session.query(JournalCell).count() == 0
    assert db_session.query(Grade).count() == 0
    first = report["rows"][0]
    for key in ("reg2", "reg3", "reg4", "reg5", "reg_nb", "fin2", "fin3", "fin4", "fin5"):
        assert key in first
    assert all(key in first["counts"] for key in ("reg2", "reg_nb", "fin5"))


def test_reference_results_are_correct(db_session, reference_journal):
    rows = _report_by_number(build_report(db_session, reference_journal.id))

    r1 = rows[1]
    assert r1["reg2"] == 3 and r1["reg3"] == 3 and r1["reg4"] == 1 and r1["reg5"] == 0
    assert r1["reg_nb"] == 3
    assert r1["n_regular"] == 7 and r1["avg_regular"] == 2.71
    assert r1["n_final"] == 0 and r1["avg_final"] is None
    assert r1["final_score"] == 2.7 and r1["status"] == "no_final" and r1["no_final"] is True

    r2 = rows[2]
    assert r2["reg2"] == 1 and r2["reg3"] == 4 and r2["reg4"] == 2 and r2["reg_nb"] == 3
    assert r2["avg_regular"] == 3.14 and r2["final_score"] == 3.1 and r2["status"] == "no_final"

    r3 = rows[3]
    assert r3["fin2"] == 1 and r3["fin3"] == 1
    assert r3["avg_regular"] == 3.3 and r3["avg_final"] == 2.5
    assert r3["final_score"] == 2.9 and r3["status"] == "ok"

    r5 = rows[5]
    # пересдачи «2 4» в первой ячейке учтены в счётчиках (12 обычных, сумма 43)
    assert r5["reg2"] == 2 and r5["reg3"] == 2 and r5["reg4"] == 7 and r5["reg5"] == 1
    assert r5["n_regular"] == 12 and r5["avg_regular"] == 3.58
    assert r5["fin4"] == 2 and r5["avg_final"] == 4.0 and r5["final_score"] == 3.8

    r6 = rows[6]
    assert r6["reg4"] == 11 and r6["reg5"] == 3 and r6["fin4"] == 4
    assert r6["avg_regular"] == 4.21 and r6["final_score"] == 4.1

    r10 = rows[10]
    assert r10["reg_nb"] == 1 and r10["fin2"] == 1
    assert r10["avg_regular"] == 3.0 and r10["avg_final"] == 2.0 and r10["final_score"] == 2.5

    r12 = rows[12]
    assert r12["reg4"] == 5 and r12["reg5"] == 11
    assert r12["n_regular"] == 16 and r12["avg_regular"] == 4.69
    assert r12["fin4"] == 1 and r12["fin5"] == 3
    assert r12["avg_final"] == 4.75 and r12["final_score"] == 4.7

    # cnt2..cnt5 — гистограмма по всем целым оценкам (обычные + итоговые)
    for row in rows.values():
        assert row["cnt2"] + row["cnt3"] + row["cnt4"] + row["cnt5"] == row["n_regular"] + row["n_final"]


def test_build_grid_structure(db_session, reference_journal):
    grid = build_grid(db_session, reference_journal.id)
    assert list(grid.keys()) == ["journal", "students", "discrepancy_count", "warnings"]
    assert len(grid["students"]) == 12
    first = grid["students"][0]
    assert first["number"] == 1
    assert "cells" not in first and "columns" not in grid
    assert first["counts"]["reg2"] == 3 and first["counts"]["reg_nb"] == 3
    assert first["second"] is None
    assert first["result"]["final_score"] == 2.7
    assert grid["discrepancy_count"] == 0
    assert any("итоговой" in w for w in grid["warnings"])


# ------------------------------------------------------------------ OCR ----

def _make_journal(db_session, group="Тестовая группа"):
    from app.db import Journal
    from app.services import get_or_create_group

    g = get_or_create_group(db_session, group)
    j = Journal(group_id=g.id, title="OCR журнал", status="processing")
    db_session.add(j)
    db_session.flush()
    return j


def test_load_ocr_result_aggregates_to_counts(db_session):
    journal = _make_journal(db_session)
    ocr = OcrResult(
        engine="test",
        columns=[
            OcrColumn(col_idx=0, header_raw="Занятие 1"),
            OcrColumn(col_idx=1, header_raw="Занятие 2"),
            OcrColumn(col_idx=2, header_raw="Итоговая 1", is_final=True),
        ],
        students=[
            OcrStudent(row_idx=0, number=1, full_name_raw="1. Иванов Иван Иванович"),
            OcrStudent(row_idx=1, number=2, full_name_raw="2. Петров Пётр Петрович"),
        ],
        cells=[
            OcrCell(row_idx=0, col_idx=0, raw_text="4+", confidence=0.95),
            OcrCell(row_idx=0, col_idx=1, raw_text="3+3", confidence=0.9),
            OcrCell(row_idx=0, col_idx=2, raw_text="5", confidence=0.99),
            OcrCell(row_idx=1, col_idx=0, raw_text="нб", confidence=0.95),
            OcrCell(row_idx=1, col_idx=1, raw_text="К", confidence=0.9),
            OcrCell(row_idx=1, col_idx=2, raw_text="подпись", confidence=0.9),
        ],
    )
    stats = load_ocr_result(db_session, journal, ocr)
    db_session.commit()
    assert stats["students"] == 2 and stats["columns"] == 3
    assert stats["cells"] == 6 and stats["grades"] == 4  # 4, 3, 3, 5
    assert stats["conflicts"] == 0

    report = build_report(db_session, journal.id)
    rows = _report_by_number(report)
    ivanov = rows[1]
    assert ivanov["reg3"] == 2 and ivanov["reg4"] == 1 and ivanov["fin5"] == 1
    assert ivanov["n_regular"] == 3 and ivanov["avg_regular"] == 3.33
    assert ivanov["n_final"] == 1 and ivanov["avg_final"] == 5.0
    assert ivanov["final_score"] == 4.2  # (3.33 + 5.0) / 2 = 4.165 -> 4.2

    petrov = rows[2]
    # «нб» и «К» — пропуски; «подпись» в итоговой колонке пропуск не формирует
    assert petrov["reg_nb"] == 2
    assert petrov["n_regular"] == 0 and petrov["n_final"] == 0
    assert petrov["final_score"] is None and petrov["status"] == "no_data"

    # матрица оценок по занятиям не сохраняется
    assert db_session.query(JournalCell).count() == 0
    assert db_session.query(Grade).count() == 0


def test_load_ocr_result_uses_layout_red_columns(db_session):
    journal = _make_journal(db_session)
    layout = uniform_layout(1000, 600, 3, 2, column_red=[False, True, False])
    ocr = OcrResult(
        engine="test",
        columns=[OcrColumn(col_idx=i) for i in range(3)],
        students=[OcrStudent(row_idx=0, number=1, full_name_raw="1. Иванов Иван")],
        cells=[
            OcrCell(row_idx=0, col_idx=0, raw_text="4"),
            OcrCell(row_idx=0, col_idx=1, raw_text="5"),
            OcrCell(row_idx=0, col_idx=2, raw_text="4"),
        ],
    )
    load_ocr_result(db_session, journal, ocr, layout=layout)
    db_session.commit()
    grid = build_grid(db_session, journal.id)
    res = grid["students"][0]["result"]
    assert res["counts"]["reg4"] == 2 and res["counts"]["fin5"] == 1
    assert res["n_regular"] == 2 and res["n_final"] == 1
    assert res["avg_regular"] == 4.0 and res["avg_final"] == 5.0
    assert res["final_score"] == 4.5


def test_load_ocr_result_marks_discrepancy_with_second_model(db_session):
    journal = _make_journal(db_session)
    ocr = OcrResult(
        engine="test",
        columns=[
            OcrColumn(col_idx=0, header_raw="Занятие 1"),
            OcrColumn(col_idx=1, header_raw="Итоговая 1", is_final=True),
        ],
        students=[OcrStudent(row_idx=0, number=1, full_name_raw="1. Иванов Иван")],
        cells=[
            OcrCell(
                row_idx=0, col_idx=0, raw_text="4", confidence=0.9, conflict=True,
                candidates=[
                    {"raw_text": "4", "primary": True},
                    {"raw_text": "5", "primary": False},
                ],
            ),
            OcrCell(row_idx=0, col_idx=1, raw_text="5", confidence=0.95),
        ],
    )
    stats = load_ocr_result(db_session, journal, ocr)
    db_session.commit()
    assert stats["conflicts"] == 1
    assert any("Проверочная модель" in w for w in stats["warnings"])

    grid = build_grid(db_session, journal.id)
    assert grid["discrepancy_count"] == 1
    assert any("расхожд" in w.lower() for w in grid["warnings"])
    st = grid["students"][0]
    assert st["counts"]["reg4"] == 1 and st["counts"]["reg5"] == 0
    assert st["second"]["reg4"] == 0 and st["second"]["reg5"] == 1
    assert st["result"]["final_score"] == 4.5

    # ручная правка счётчиков снимает расхождение
    set_student_counts(db_session, journal.id, st["id"], {
        "reg2": 0, "reg3": 0, "reg4": 1, "reg5": 0, "reg_nb": 0,
        "fin2": 0, "fin3": 0, "fin4": 0, "fin5": 1,
    })
    db_session.commit()
    grid2 = build_grid(db_session, journal.id)
    assert grid2["discrepancy_count"] == 0
    assert grid2["students"][0]["second"] is None


def test_rerecognition_replaces_previous_data(db_session):
    journal = _make_journal(db_session, group="Повтор")
    ocr = OcrResult(
        engine="test",
        columns=[OcrColumn(col_idx=0), OcrColumn(col_idx=1, is_final=True)],
        students=[OcrStudent(row_idx=0, number=1, full_name_raw="1. Иванов Иван")],
        cells=[OcrCell(row_idx=0, col_idx=0, raw_text="4"), OcrCell(row_idx=0, col_idx=1, raw_text="5")],
    )
    load_ocr_result(db_session, journal, ocr)
    db_session.commit()
    load_ocr_result(db_session, journal, ocr)
    db_session.commit()
    assert db_session.query(JournalCell).count() == 0
    assert db_session.query(Grade).count() == 0
    rows = db_session.query(StudentResultRow).all()
    assert len(rows) == 1
    assert rows[0].reg4 == 1 and rows[0].fin5 == 1


# --------------------------------------------------------------- правки ----

def test_set_student_counts_recalculates_totals(db_session, reference_journal):
    grid = build_grid(db_session, reference_journal.id)
    st = grid["students"][0]  # №1 Багомедов
    assert st["result"]["final_score"] == 2.7

    row = set_student_counts(db_session, reference_journal.id, st["id"], {
        "reg2": 0, "reg3": 0, "reg4": 3, "reg5": 1, "reg_nb": 0,
        "fin2": 0, "fin3": 0, "fin4": 1, "fin5": 1,
    })
    db_session.commit()
    assert (row.reg4, row.reg5, row.fin4, row.fin5) == (3, 1, 1, 1)
    # обычные (4*3 + 5)/4 = 4.25; итоговые (4 + 5)/2 = 4.5; итог (4.25 + 4.5)/2 = 4.375 -> 4.4
    assert float(row.avg_regular) == 4.25
    assert float(row.avg_final) == 4.5
    assert float(row.final_score) == 4.4
    assert row.status == "ok"

    report = _report_by_number(build_report(db_session, reference_journal.id))
    assert report[1]["reg4"] == 3 and report[1]["final_score"] == 4.4

    with pytest.raises(ValueError):
        set_student_counts(db_session, reference_journal.id, st["id"], {"reg2": -1})
    with pytest.raises(ValueError):
        set_student_counts(db_session, reference_journal.id, st["id"], {"reg2": True})
    with pytest.raises(ValueError):
        set_student_counts(db_session, reference_journal.id, st["id"], {"reg2": 1.5})
    with pytest.raises(ValueError):
        set_student_counts(db_session, reference_journal.id, 999999, {"reg2": 0})
    with pytest.raises(ValueError):
        set_student_counts(db_session, 999999, st["id"], {"reg2": 0})


def test_remove_student_from_journal(db_session, reference_journal):
    from app.db import Student

    grid = build_grid(db_session, reference_journal.id)
    victim = grid["students"][0]
    res = remove_student_from_journal(db_session, reference_journal.id, victim["id"])
    db_session.commit()

    assert res["results"] == 1 and res["cells"] == 0 and res["grades"] == 0
    assert res["student_deleted"] is True
    assert res["students"] == 11
    assert db_session.get(Student, victim["id"]) is None
    assert db_session.query(StudentResultRow).filter_by(student_id=victim["id"]).count() == 0

    grid2 = build_grid(db_session, reference_journal.id)
    assert len(grid2["students"]) == 11
    assert all(s["id"] != victim["id"] for s in grid2["students"])
    assert len(build_report(db_session, reference_journal.id)["rows"]) == 11

    with pytest.raises(ValueError):
        remove_student_from_journal(db_session, reference_journal.id, 999999)
    with pytest.raises(ValueError):
        remove_student_from_journal(db_session, 999999, victim["id"])


def test_remove_student_keeps_student_used_in_other_journal(db_session, reference_journal):
    from app.db import Journal, Student

    grid = build_grid(db_session, reference_journal.id)
    victim = grid["students"][0]
    # тот же студент (та же группа) есть и в другом журнале
    other = Journal(group_id=reference_journal.group_id, title="Другой журнал", status="processing")
    db_session.add(other)
    db_session.flush()
    ocr = OcrResult(
        engine="test",
        columns=[OcrColumn(col_idx=0)],
        students=[OcrStudent(row_idx=0, number=victim["number"], full_name_raw=victim["full_name"])],
        cells=[OcrCell(row_idx=0, col_idx=0, raw_text="4")],
    )
    load_ocr_result(db_session, other, ocr)
    db_session.commit()
    assert db_session.query(StudentResultRow).filter_by(journal_id=other.id, student_id=victim["id"]).count() == 1

    res = remove_student_from_journal(db_session, reference_journal.id, victim["id"])
    db_session.commit()
    assert res["student_deleted"] is False
    assert db_session.get(Student, victim["id"]) is not None
    # данные в другом журнале не тронуты
    assert db_session.query(StudentResultRow).filter_by(journal_id=other.id, student_id=victim["id"]).count() == 1


def test_recalc_journal_returns_all_students(db_session, reference_journal):
    rows = recalc_journal(db_session, reference_journal.id)
    db_session.commit()
    assert len(rows) == 12
    assert all(isinstance(r, StudentResultRow) for r in rows)


def test_reference_credit_column_kept_in_totals(db_session):
    ref = {
        "group": "Тест-зачёт",
        "title": "Зачёт",
        "columns": [
            {"header_raw": "Занятие 1"},
            {"header_raw": "Итоговая 1"},
            {"header_raw": "Зачёт", "kind": "credit"},
        ],
        "students": [{"number": 1, "full_name_raw": "1. Иванов Иван", "cells": ["4", "5", "4"]}],
    }
    journal = load_reference(db_session, ref)
    db_session.commit()
    row = _report_by_number(build_report(db_session, journal.id))[1]
    assert row["reg4"] == 1 and row["fin5"] == 1
    assert row["counts"]["reg4"] == 1 and row["counts"]["fin5"] == 1
    assert row["n_credit"] == 1 and row["avg_credit"] == 4.0
    # база (4.0 + 5.0)/2 = 4.5; + средний зачёт 4.0 = 8.5
    assert row["final_score"] == 8.5 and row["status"] == "ok"


# --------------------------------------------------------------- экспорт ----

def test_report_exports(db_session, reference_journal):
    report = build_report(db_session, reference_journal.id)

    parsed = json.loads(report_to_json(report))
    assert parsed["rows"][0]["full_name"].startswith("Багомедов")
    assert parsed["rows"][0]["final_score"] == 2.7
    assert parsed["rows"][0]["counts"]["reg2"] == 3

    csv_bytes = report_to_csv(report)
    assert csv_bytes.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM
    text = csv_bytes.decode("utf-8-sig")
    lines = text.strip().splitlines()
    assert len(lines) == 13  # заголовок + 12 студентов
    header = lines[0].split(";")
    assert header[:3] == ["№", "ФИО", "Обычных 2"]
    assert len(header) == 18
    assert header[-1] == "Статус"
    assert "Багомедов Виталий Витальевич" in lines[1]

    xlsx_bytes = report_to_xlsx(report)
    wb = load_workbook(io.BytesIO(xlsx_bytes))
    # без расхождений второй лист не создаётся
    assert wb.sheetnames == ["Итоги"]
    ws = wb["Итоги"]
    assert [c.value for c in ws[1]][:4] == ["№", "ФИО", "Обычных 2", "Обычных 3"]
    assert ws.max_row == 13 and ws.max_column == 18
    assert ws.cell(row=2, column=2).value.startswith("Багомедов")
    assert ws.cell(row=2, column=3).value == 3  # Обычных 2 у №1
    assert [c.value for c in ws[1]][15] == "Зачёт"
    assert ws.cell(row=2, column=17).value == 2.7


def test_report_xlsx_adds_discrepancies_sheet(db_session, reference_journal):
    report = build_report(db_session, reference_journal.id)
    rows = json.loads(json.dumps(report))
    first = rows["rows"][0]
    second = dict(first["counts"])
    second["reg4"] = second["reg4"] + 1
    first["second"] = second

    wb = load_workbook(io.BytesIO(report_to_xlsx(rows)))
    assert wb.sheetnames == ["Итоги", "Расхождения"]
    ws2 = wb["Расхождения"]
    assert ws2.cell(row=2, column=1).value == 1
    assert ws2.cell(row=2, column=2).value.startswith("Багомедов")
    # колонка «Обычных 4» — 5-я (№, ФИО, Обычных 2, 3, 4 ...)
    assert ws2.cell(row=2, column=5).value == 2
    assert ws2.max_row == 2


def test_compare_identical_reports(db_session, reference_journal):
    report = build_report(db_session, reference_journal.id)
    metrics = compare_reports(report, report)
    assert metrics["students_matched"] == 12
    assert metrics["grade_accuracy"] == 1.0
    assert metrics["final_accuracy"] == 1.0
    assert metrics["avg_final_accuracy"] == 1.0
    assert metrics["avg_regular_accuracy"] == 1.0


def test_compare_detects_differences(db_session, reference_journal):
    ref_report = build_report(db_session, reference_journal.id)
    cand_report = json.loads(report_to_json(ref_report))
    # портим первого студента: убираем одну 2 и меняем итог
    row = cand_report["rows"][0]
    row["reg2"] = row["reg2"] - 1
    row["final_score"] = 3.0

    metrics = compare_reports(ref_report, cand_report)
    assert metrics["grade_accuracy"] < 1.0
    assert metrics["final_accuracy"] < 1.0
    first = metrics["details"][0]
    assert first["final_ok"] is False
    assert first["counts_matched"] == first["counts_total"] - 1
    assert first["ref_counts"]["reg2"] != first["cand_counts"]["reg2"]


def test_exports_escape_formula_injection():
    counts = {
        "reg2": 1, "reg3": 0, "reg4": 0, "reg5": 0, "reg_nb": 0,
        "fin2": 0, "fin3": 0, "fin4": 0, "fin5": 1,
    }
    row = {
        "student_id": 1, "number": 1, "full_name": "=1+1",
        **counts, "counts": counts,
        "n_regular": 1, "avg_regular": 2.0, "n_final": 1, "avg_final": 5.0,
        "n_credit": 0, "avg_credit": 0.0, "final_score": 3.5,
        "status": "ok", "status_label": "ok",
        "second": {**counts, "reg2": 2},
    }
    report = {"rows": [row]}
    csv_text = report_to_csv(report).decode("utf-8-sig")
    assert "'=1+1" in csv_text and ";=1+1" not in csv_text

    wb = load_workbook(io.BytesIO(report_to_xlsx(report)))
    assert wb["Итоги"].cell(row=2, column=2).value == "'=1+1"
    assert wb["Расхождения"].cell(row=2, column=2).value == "'=1+1"
