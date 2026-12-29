"""Тесты сервисного слоя: загрузка эталона/OCR, правки, пересчёт, отчёты, сравнение."""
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
    add_column,
    apply_cell_edit,
    build_grid,
    build_report,
    load_ocr_result,
    load_reference,
    recalc_journal,
    remove_column,
    set_column_kind,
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


def test_reference_loads_all_students_and_columns(db_session, reference_journal):
    report = build_report(db_session, reference_journal.id)
    assert len(report["rows"]) == 12
    assert len(report["columns"]) == 12
    assert [c["col_idx"] for c in report["columns"] if c["is_final"]] == [7, 11]
    # оценки эталона сохранены как manual
    sources = {g.source for g in db_session.query(Grade).all()}
    assert sources == {"manual"}


def test_reference_results_are_correct(db_session, reference_journal):
    rows = _report_by_number(build_report(db_session, reference_journal.id))

    r1 = rows[1]
    assert r1["n_regular"] == 7 and r1["avg_regular"] == 2.71
    assert r1["n_final"] == 0 and r1["avg_final"] is None
    assert r1["final_score"] == 2.7 and r1["status"] == "no_final" and r1["no_final"] is True

    r3 = rows[3]
    assert r3["avg_regular"] == 3.3 and r3["avg_final"] == 2.5
    assert r3["final_score"] == 2.9 and r3["status"] == "ok"
    assert r3["final_grades"] == [2, 3]

    r5 = rows[5]
    # пересдачи «2 4» в первой ячейке учтены (12 оценок, сумма 43)
    assert r5["n_regular"] == 12 and sum(r5["regular_grades"]) == 43
    assert r5["avg_regular"] == 3.58 and r5["avg_final"] == 4.0 and r5["final_score"] == 3.8

    r10 = rows[10]
    assert r10["avg_regular"] == 3.0 and r10["avg_final"] == 2.0 and r10["final_score"] == 2.5

    r12 = rows[12]
    assert r12["n_regular"] == 16 and r12["avg_regular"] == 4.69
    assert r12["avg_final"] == 4.75 and r12["final_score"] == 4.7
    # счётчики 2/3/4/5 включают итоговые оценки
    assert r12["cnt2"] + r12["cnt3"] + r12["cnt4"] + r12["cnt5"] == r12["n_regular"] + r12["n_final"]


def test_build_grid_structure(db_session, reference_journal):
    grid = build_grid(db_session, reference_journal.id)
    assert len(grid["students"]) == 12
    assert grid["students"][0]["number"] == 1
    assert len(grid["students"][0]["cells"]) == 12
    first = grid["students"][0]
    assert first["cells"][0]["raw_text"] == "2"
    assert first["cells"][7]["is_final"] is True
    assert first["result"]["final_score"] == 2.7
    assert grid["needs_review_count"] == 0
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


def test_load_ocr_result_normalizes_and_calculates(db_session):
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
    assert stats["grades"] == 4  # 4, 3, 3, 5

    report = build_report(db_session, journal.id)
    rows = _report_by_number(report)
    ivanov = rows[1]
    assert ivanov["regular_grades"] == [3, 3, 4]
    assert ivanov["final_grades"] == [5]
    assert ivanov["avg_regular"] == 3.33 and ivanov["avg_final"] == 5.0
    assert ivanov["final_score"] == 4.2  # (3.33 + 5.0) / 2 = 4.165 -> 4.2

    petrov = rows[2]
    assert petrov["n_regular"] == 0 and petrov["n_final"] == 0
    assert petrov["final_score"] is None and petrov["status"] == "no_data"

    # «подпись» — нечисловой текст: ячейка помечена needs_review, оценок нет
    cell = db_session.query(JournalCell).filter_by(raw_text="подпись").one()
    assert cell.needs_review is True and cell.confidence is not None and cell.confidence < 0.6
    assert db_session.query(Grade).filter_by(cell_id=cell.id).count() == 0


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
    finals = [c["col_idx"] for c in grid["columns"] if c["is_final"]]
    assert finals == [1]
    res = grid["students"][0]["result"]
    assert res["n_regular"] == 2 and res["n_final"] == 1
    assert res["avg_regular"] == 4.0 and res["avg_final"] == 5.0
    assert res["final_score"] == 4.5


def test_rerecognition_replaces_previous_data(db_session):
    journal = _make_journal(db_session)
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
    assert db_session.query(JournalCell).count() == 2
    assert db_session.query(Grade).count() == 2
    assert db_session.query(StudentResultRow).count() == 1


# --------------------------------------------------------------- правки ----

def test_apply_cell_edit_recalculates(db_session, reference_journal):
    report = _report_by_number(build_report(db_session, reference_journal.id))
    assert report[1]["final_score"] == 2.7

    cell = (
        db_session.query(JournalCell)
        .join(Grade, Grade.cell_id == JournalCell.id, isouter=True)
        .filter(JournalCell.col_idx == 0)
        .all()
    )
    student1_id = next(r["student_id"] for r in report.values() if r["number"] == 1)
    cell = db_session.query(JournalCell).filter_by(student_id=student1_id, col_idx=0).one()
    assert cell.raw_text == "2"

    apply_cell_edit(db_session, cell.id, raw_text="5", reviewed_by="tester")
    db_session.commit()

    cell = db_session.get(JournalCell, cell.id)
    assert cell.reviewed_by == "tester" and cell.needs_review is False and cell.confidence == 1.0
    grades = db_session.query(Grade).filter_by(cell_id=cell.id).all()
    assert [g.value for g in grades] == [5] and grades[0].source == "manual"

    report = _report_by_number(build_report(db_session, reference_journal.id))
    # было [2,2,4,3,3,3,2] -> стало [5,2,4,3,3,3,2]: 22/7 = 3.14
    assert report[1]["avg_regular"] == 3.14
    assert report[1]["final_score"] == 3.1


def test_apply_cell_edit_clears_grades_and_sets_review_false(db_session, reference_journal):
    student = db_session.query(JournalCell).filter_by(col_idx=0).first()
    apply_cell_edit(db_session, student.id, raw_text="нб")
    db_session.commit()
    assert db_session.query(Grade).filter_by(cell_id=student.id).count() == 0
    cell = db_session.get(JournalCell, student.id)
    assert cell.raw_text == "нб" and cell.needs_review is False


def test_apply_cell_edit_values_override_and_validation(db_session, reference_journal):
    # обычная колонка: 1..5
    cell = db_session.query(JournalCell).filter_by(col_idx=1).first()
    apply_cell_edit(db_session, cell.id, values=[5, 4])
    db_session.commit()
    assert sorted(g.value for g in db_session.query(Grade).filter_by(cell_id=cell.id)) == [4, 5]
    with pytest.raises(ValueError):
        apply_cell_edit(db_session, cell.id, values=[6])

    # итоговая колонка: 2..5
    final_cell = db_session.query(JournalCell).filter_by(col_idx=7).first()
    with pytest.raises(ValueError):
        apply_cell_edit(db_session, final_cell.id, values=[1])
    apply_cell_edit(db_session, final_cell.id, values=[5])
    db_session.commit()
    assert [g.value for g in db_session.query(Grade).filter_by(cell_id=final_cell.id)] == [5]


def test_apply_cell_edit_missing_cell(db_session):
    with pytest.raises(ValueError):
        apply_cell_edit(db_session, 99999, raw_text="4")


def test_remove_student_from_journal(db_session, reference_journal):
    from app.db import Student
    from app.services import remove_student_from_journal

    grid = build_grid(db_session, reference_journal.id)
    victim = grid["students"][0]
    res = remove_student_from_journal(db_session, reference_journal.id, victim["id"])
    db_session.commit()

    assert res["cells"] == 12 and res["grades"] > 0 and res["student_deleted"] is True
    assert res["students"] == 11
    assert db_session.get(Student, victim["id"]) is None
    assert db_session.query(JournalCell).filter_by(student_id=victim["id"]).count() == 0
    assert db_session.query(Grade).filter_by(student_id=victim["id"]).count() == 0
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
    from app.services import remove_student_from_journal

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
    assert db_session.query(JournalCell).filter_by(journal_id=other.id, student_id=victim["id"]).count() == 1

    res = remove_student_from_journal(db_session, reference_journal.id, victim["id"])
    db_session.commit()
    assert res["student_deleted"] is False
    assert db_session.get(Student, victim["id"]) is not None
    # данные в другом журнале не тронуты
    assert db_session.query(JournalCell).filter_by(journal_id=other.id, student_id=victim["id"]).count() == 1


def test_recalc_journal_returns_all_students(db_session, reference_journal):
    rows = recalc_journal(db_session, reference_journal.id)
    db_session.commit()
    assert len(rows) == 12
    assert all(isinstance(r, StudentResultRow) for r in rows)


# --------------------------------------------------------------- экспорт ----

def test_report_exports(db_session, reference_journal):
    report = build_report(db_session, reference_journal.id)
    grid = build_grid(db_session, reference_journal.id)

    parsed = json.loads(report_to_json(report))
    assert parsed["rows"][0]["full_name"].startswith("Багомедов")
    assert parsed["rows"][0]["final_score"] == 2.7

    csv_bytes = report_to_csv(report)
    assert csv_bytes.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM
    text = csv_bytes.decode("utf-8-sig")
    lines = text.strip().splitlines()
    assert len(lines) == 13  # заголовок + 12 студентов
    assert lines[0].split(";")[:3] == ["№", "ФИО", "2"]
    assert "Багомедов Виталий Витальевич" in lines[1]

    xlsx_bytes = report_to_xlsx(report, grid)
    wb = load_workbook(io.BytesIO(xlsx_bytes))
    assert wb.sheetnames == ["Итоги", "Сырые ячейки"]
    ws = wb["Итоги"]
    assert [c.value for c in ws[1]][:4] == ["№", "ФИО", "2", "3"]
    assert ws.max_row == 13
    assert ws.cell(row=2, column=2).value.startswith("Багомедов")
    assert [c.value for c in ws[1]][10] == "Зачёт"
    assert ws.cell(row=2, column=12).value == 2.7
    ws2 = wb["Сырые ячейки"]
    assert ws2.max_row == 13 and ws2.cell(row=2, column=3).value == "2"


def test_compare_identical_reports(db_session, reference_journal):
    report = build_report(db_session, reference_journal.id)
    metrics = compare_reports(report, report)
    assert metrics["students_matched"] == 12
    assert metrics["grade_accuracy"] == 1.0
    assert metrics["final_accuracy"] == 1.0
    assert metrics["avg_final_accuracy"] == 1.0


def test_compare_detects_differences(db_session, reference_journal):
    ref_report = build_report(db_session, reference_journal.id)
    cand_report = json.loads(report_to_json(ref_report))
    # портим первого студента: убираем одну 2 и меняем итог
    row = cand_report["rows"][0]
    row["regular_grades"] = row["regular_grades"][1:]
    row["final_score"] = 3.0

    metrics = compare_reports(ref_report, cand_report)
    assert metrics["grade_accuracy"] < 1.0
    assert metrics["final_accuracy"] < 1.0
    first = metrics["details"][0]
    assert first["final_ok"] is False
    assert first["grades_matched"] == first["grades_total"] - 1


# ------------------------------------------------------------ занятия ----

def _lesson_nos(db_session, journal_id):
    from app.db import JournalColumn

    cols = (
        db_session.query(JournalColumn)
        .filter(JournalColumn.journal_id == journal_id)
        .order_by(JournalColumn.col_idx, JournalColumn.id)
        .all()
    )
    return [c.lesson_no for c in cols]


def test_ocr_lesson_columns_grouped_in_pairs(db_session):
    journal = _make_journal(db_session)
    n = 5
    ocr = OcrResult(
        engine="test",
        columns=[OcrColumn(col_idx=i) for i in range(n)],
        students=[OcrStudent(row_idx=0, number=1, full_name_raw="1. Иванов Иван")],
        cells=[OcrCell(row_idx=0, col_idx=i, raw_text="4") for i in range(n)],
    )
    load_ocr_result(db_session, journal, ocr)
    db_session.commit()
    # (0,1) -> занятие 0, (2,3) -> занятие 1, одиночная 4 -> занятие 2
    assert _lesson_nos(db_session, journal.id) == [0, 0, 1, 1, 2]

    grid = build_grid(db_session, journal.id)
    assert [c["lesson_no"] for c in grid["columns"]] == [0, 0, 1, 1, 2]
    assert [c["lesson_no"] for c in grid["students"][0]["cells"]] == [0, 0, 1, 1, 2]


def test_ocr_final_column_breaks_lesson_group(db_session):
    journal = _make_journal(db_session)
    ocr = OcrResult(
        engine="test",
        columns=[
            OcrColumn(col_idx=0),
            OcrColumn(col_idx=1),
            OcrColumn(col_idx=2, is_final=True),
            OcrColumn(col_idx=3),
            OcrColumn(col_idx=4),
        ],
        students=[OcrStudent(row_idx=0, number=1, full_name_raw="1. Иванов Иван")],
        cells=[OcrCell(row_idx=0, col_idx=i, raw_text="4") for i in range(5)],
    )
    load_ocr_result(db_session, journal, ocr)
    db_session.commit()
    assert _lesson_nos(db_session, journal.id) == [0, 0, None, 1, 1]


def test_reference_lesson_numbers(db_session, reference_journal):
    # 10 обычных колонок -> занятия 0..6, итоговая, 7..9, итоговая
    assert _lesson_nos(db_session, reference_journal.id) == [
        0, 1, 2, 3, 4, 5, 6, None, 7, 8, 9, None,
    ]


def test_add_and_remove_column_renumbers_lessons(db_session):
    journal = _make_journal(db_session)
    ocr = OcrResult(
        engine="test",
        columns=[OcrColumn(col_idx=i) for i in range(4)],
        students=[OcrStudent(row_idx=0, number=1, full_name_raw="1. Иванов Иван")],
        cells=[OcrCell(row_idx=0, col_idx=i, raw_text="4") for i in range(4)],
    )
    load_ocr_result(db_session, journal, ocr)
    db_session.commit()
    assert _lesson_nos(db_session, journal.id) == [0, 0, 1, 1]

    new_col = add_column(db_session, journal.id, kind="lesson")
    db_session.commit()
    assert new_col.lesson_no == 2
    assert new_col.header_raw == "Занятие 3"
    assert _lesson_nos(db_session, journal.id) == [0, 0, 1, 1, 2]

    # удаляем второй столбец первой пары: оставшаяся колонка становится одиночным занятием
    cols = (
        db_session.query(type(new_col))
        .filter_by(journal_id=journal.id)
        .order_by(type(new_col).col_idx)
        .all()
    )
    remove_column(db_session, cols[1].id)
    db_session.commit()
    assert _lesson_nos(db_session, journal.id) == [0, 1, 1, 2]


def test_set_column_kind_updates_lesson_no(db_session):
    journal = _make_journal(db_session)
    ocr = OcrResult(
        engine="test",
        columns=[OcrColumn(col_idx=i) for i in range(4)],
        students=[OcrStudent(row_idx=0, number=1, full_name_raw="1. Иванов Иван")],
        cells=[OcrCell(row_idx=0, col_idx=i, raw_text="4") for i in range(4)],
    )
    load_ocr_result(db_session, journal, ocr)
    db_session.commit()
    from app.db import JournalColumn

    cols = (
        db_session.query(JournalColumn)
        .filter_by(journal_id=journal.id)
        .order_by(JournalColumn.col_idx)
        .all()
    )
    # первая колонка пары -> итоговая: номер снимается, вторая остаётся занятием 0
    set_column_kind(db_session, cols[0].id, "final")
    db_session.commit()
    assert _lesson_nos(db_session, journal.id) == [None, 0, 1, 1]

    # возвращаем обратно в занятия: отдельное занятие + оставшаяся пара + одиночная
    set_column_kind(db_session, cols[0].id, "lesson")
    db_session.commit()
    assert _lesson_nos(db_session, journal.id) == [0, 1, 2, 2]
