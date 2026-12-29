"""Тесты нормализации ячеек и разбора шапок (раздел 2.3 плана)."""
from datetime import date

import pytest

from app.parsing import (
    classify_column,
    clean_full_name,
    is_final_header,
    normalize_cell,
    parse_date,
    parse_grades,
    parse_student_header,
)
from app.parsing.normalize import (
    REASON_ABSENCE,
    REASON_AMBIGUOUS,
    REASON_EMPTY,
    REASON_INVALID_DIGIT,
    REASON_OK,
    REASON_UNKNOWN_TEXT,
)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("4", [4]),
        ("4+", [4]),
        ("4-", [4]),
        ("5+", [5]),
        ("3+3", [3, 3]),
        ("4/4", [4, 4]),
        ("2+2", [2, 2]),
        ("4-3", [4, 3]),
        ("4 4", [4, 4]),
        ("4,4", [4, 4]),
        ("4;5", [4, 5]),
        (" 4 ", [4]),
        ("З", [3]),  # рукописная «З» вместо 3
        ("3+ 3", [3, 3]),
        ("4.", [4]),
    ],
)
def test_valid_cells(raw, expected):
    p = normalize_cell(raw)
    assert list(p.values) == expected
    assert p.needs_review is False
    assert p.reason == REASON_OK
    assert p.is_final is False


@pytest.mark.parametrize(
    "raw",
    ["", "   ", "-", "—", "–", ".", "нб", "н/б", "н.б", "не был", "НЕ БЫЛ", "не была", "нб (не был)",
     "К", "к", "on", "оп", "on ", "отсутствовал", "нет", "н/а", "·", "..."],
)
def test_absent_and_empty_cells(raw):
    p = normalize_cell(raw)
    assert p.values == ()
    assert p.needs_review is False
    assert p.reason in (REASON_EMPTY, REASON_ABSENCE)


def test_empty_cell_confidence_high():
    p = normalize_cell("")
    assert p.confidence >= 0.95
    assert p.is_empty


def test_absence_marker_confidence():
    p = normalize_cell("нб")
    assert p.reason == REASON_ABSENCE
    assert p.confidence >= 0.9


@pytest.mark.parametrize("raw", ["подпись", "Иванов", "осв", "4 нб", "нб 4", "болел"])
def test_unknown_or_ambiguous_text_needs_review(raw):
    p = normalize_cell(raw)
    assert p.values == ()
    assert p.needs_review is True
    assert p.reason in (REASON_UNKNOWN_TEXT, REASON_AMBIGUOUS)


@pytest.mark.parametrize("raw,kept,rejected", [("6", [], (6,)), ("0", [], (0,)), ("9", [], (9,)), ("4 7", [4], (7,)), ("10", [1], (0,))])
def test_out_of_range_digits(raw, kept, rejected):
    p = normalize_cell(raw)
    assert list(p.values) == kept
    assert p.rejected_digits == rejected
    assert p.needs_review is True
    assert p.reason == REASON_INVALID_DIGIT


def test_final_cell_range_and_flag():
    p = normalize_cell("5", is_final=True)
    assert p.values == (5,) and p.is_final is True
    # для итоговой оценка 1 недопустима
    p1 = normalize_cell("1", is_final=True)
    assert p1.values == () and p1.needs_review is True


def test_ocr_confidence_propagates():
    p = normalize_cell("4", ocr_confidence=0.5, min_confidence=0.6)
    assert p.values == (4,)
    assert p.confidence == pytest.approx(0.5)
    assert p.needs_review is True  # ниже порога

    p2 = normalize_cell("4", ocr_confidence=0.95)
    assert p2.confidence == pytest.approx(0.95)
    assert p2.needs_review is False


def test_parse_grades_shortcut():
    assert parse_grades("4+") == [4]
    assert parse_grades("3+3") == [3, 3]
    assert parse_grades("нб (не был)") == []
    assert parse_grades("К") == []
    assert parse_grades("5", is_final=True) == [5]


def test_parsed_cell_as_dict():
    d = normalize_cell("3+3").as_dict()
    assert d["values"] == [3, 3]
    assert d["is_final"] is False
    assert d["reason"] == "ok"
    assert 0 <= d["confidence"] <= 1


# --------------------------- шапки / даты / ФИО ---------------------------

@pytest.mark.parametrize(
    "raw,expected",
    [
        ("09/02", date(2000, 2, 9)),
        ("9.02", date(2000, 2, 9)),
        ("09/02/26", date(2026, 2, 9)),
        ("09/02/2026", date(2026, 2, 9)),
        ("24/12", date(2000, 12, 24)),
        ("9 фев", date(2000, 2, 9)),
        ("1 марта", None),  # «мар» + 'та' -> сработает префикс
    ],
)
def test_parse_date(raw, expected):
    if raw == "1 марта":
        assert parse_date(raw) == date(2000, 3, 1)
    else:
        assert parse_date(raw) == expected


def test_parse_date_with_year_and_garbage():
    assert parse_date("26/02 Итоговая", default_year=2026) == date(2026, 2, 26)
    assert parse_date("Дата") is None
    assert parse_date("") is None
    assert parse_date("99/99") is None


@pytest.mark.parametrize(
    "raw,red,expected",
    [
        ("Итоговая", False, True),
        ("Concluding", False, True),
        ("итого за семестр", False, True),
        ("09/02", True, True),
        ("09/02", False, False),
        ("Тема 12", False, False),
    ],
)
def test_is_final_header(raw, red, expected):
    assert is_final_header(raw, is_red=red) is expected


def test_classify_column():
    c = classify_column("26/02", default_year=2026)
    assert c.date == date(2026, 2, 26) and c.is_final is False and c.kind == "lesson"
    c2 = classify_column("Итоговая", is_red=True, default_year=2026)
    assert c2.is_final is True and c2.kind == "final" and c2.date is None
    c3 = classify_column("24/12 Concluding", default_year=2026)
    assert c3.is_final is True and c3.date == date(2026, 12, 24)


def test_parse_student_header():
    assert parse_student_header("3. Валуев Андрей") == (3, "Валуев Андрей")
    assert parse_student_header("12 Сидорчук Юлия") == (12, "Сидорчук Юлия")
    assert parse_student_header("1) Ахаев") == (1, "Ахаев")
    assert parse_student_header("Без номера") == (None, "Без номера")
    assert clean_full_name("  5.  Кузнецова   Анна ") == "Кузнецова Анна"
