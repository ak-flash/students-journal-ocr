"""Тесты чистой логики расчётов (раздел 1 плана)."""
from decimal import Decimal

import pytest

from app.calc import (
    STATUS_CREDIT_ONLY,
    STATUS_NO_DATA,
    STATUS_NO_FINAL,
    STATUS_NO_REGULAR,
    STATUS_OK,
    compute_from_items,
    compute_journal,
    compute_student,
)


def test_basic_average_and_final_score():
    r = compute_student([4, 5, 4, 4], [5, 4])
    assert r.n_regular == 4 and r.n_final == 2
    assert r.avg_regular == Decimal("4.25")
    assert r.avg_final == Decimal("4.50")
    # (4.25 + 4.50) / 2 = 4.375 -> 4.4
    assert r.final_score == Decimal("4.4")
    assert r.status == STATUS_OK
    assert r.no_final is False


def test_rounding_to_two_decimals_half_up():
    # 13/3 = 4.333... -> 4.33
    r = compute_student([4, 4, 5], [5])
    assert r.avg_regular == Decimal("4.33")
    assert r.avg_final == Decimal("5.00")
    # (4.33 + 5.00) / 2 = 4.665 -> 4.7
    assert r.final_score == Decimal("4.7")


def test_final_score_uses_already_rounded_averages():
    # 13/3 = 4.3333 -> 4.33; 14/3 = 4.6667 -> 4.67
    r = compute_student([4, 4, 5], [4, 5, 5])
    assert r.avg_regular == Decimal("4.33")
    assert r.avg_final == Decimal("4.67")
    # (4.33 + 4.67) / 2 = 4.50 -> 4.5
    assert r.final_score == Decimal("4.5")


def test_half_up_not_bankers():
    # avg_regular = 17/4 = 4.25 -> итог без итоговых = 4.3 (а не 4.2 как у round())
    r = compute_student([4, 4, 4, 5])
    assert r.avg_regular == Decimal("4.25")
    assert r.final_score == Decimal("4.3")
    # avg_final = 33/8 = 4.125 -> 4.13
    r2 = compute_student([4, 4, 4, 5], [4, 4, 4, 4, 4, 4, 4, 5])
    assert r2.avg_final == Decimal("4.13")
    # (4.25 + 4.13) / 2 = 4.19 -> 4.2
    assert r2.final_score == Decimal("4.2")


def test_no_final_grades():
    r = compute_student([5, 4, 4], [])
    assert r.status == STATUS_NO_FINAL
    assert r.no_final is True
    assert r.avg_final is None
    assert r.avg_regular == Decimal("4.33")
    assert r.final_score == Decimal("4.3")  # round(4.33, 1)


def test_no_regular_grades():
    r = compute_student([], [4, 5])
    assert r.status == STATUS_NO_REGULAR
    assert r.no_final is False
    assert r.avg_regular is None
    assert r.avg_final == Decimal("4.50")
    assert r.final_score == Decimal("4.5")


def test_no_grades_at_all():
    r = compute_student([], [])
    assert r.status == STATUS_NO_DATA
    assert r.no_final is True
    assert r.avg_regular is None and r.avg_final is None and r.final_score is None
    assert (r.cnt2, r.cnt3, r.cnt4, r.cnt5) == (0, 0, 0, 0)


def test_histogram_counts_all_grades_by_default():
    r = compute_student([2, 3, 3, 4, 5, 5], [4, 3])
    # обычные: 2:1, 3:2, 4:1, 5:2; итоговые: 3:1, 4:1
    assert (r.cnt2, r.cnt3, r.cnt4, r.cnt5) == (1, 3, 2, 2)
    assert r.regular_counts[3] == 2 and r.regular_counts[4] == 1
    assert r.final_counts[3] == 1 and r.final_counts[4] == 1


def test_histogram_flag_excludes_finals():
    r = compute_student([2, 3, 3, 4, 5, 5], [4, 3], count_finals_in_histogram=False)
    assert (r.cnt2, r.cnt3, r.cnt4, r.cnt5) == (1, 2, 1, 2)
    # раздельная разбивка всё равно содержит итоговые
    assert r.final_counts[4] == 1 and r.final_counts[3] == 1


def test_invalid_values_are_ignored_and_reported():
    r = compute_student([0, 6, 4, 5], [1, 5])
    assert r.n_regular == 2 and r.avg_regular == Decimal("4.50")
    assert r.n_final == 1 and r.avg_final == Decimal("5.00")
    assert r.invalid_regular == (0, 6)
    assert r.invalid_final == (1,)
    assert r.final_score == Decimal("4.8")  # (4.5 + 5.0) / 2 = 4.75 -> 4.8


def test_from_items_splits_regular_and_final():
    r = compute_from_items([(4, False), (5, False), (4, False), (5, True), (4, True)])
    assert r.n_regular == 3 and r.n_final == 2
    assert r.avg_regular == Decimal("4.33")
    assert r.avg_final == Decimal("4.50")
    assert r.final_score == Decimal("4.4")  # (4.33 + 4.5) / 2 = 4.415 -> 4.4


def test_non_int_grade_raises():
    with pytest.raises(TypeError):
        compute_student(["4"], [])  # type: ignore[list-item]


def test_compute_journal_maps_students():
    res = compute_journal({1: ([4, 5], [5]), 2: ([], [])})
    assert res[1].final_score == Decimal("4.8")  # (4.5 + 5.0) / 2
    assert res[2].status == STATUS_NO_DATA


def test_as_dict_json_friendly():
    d = compute_student([4, 5], [5]).as_dict()
    assert d["avg_regular"] == 4.5 and d["avg_final"] == 5.0 and d["final_score"] == 4.8
    assert d["cnt4"] == 1 and d["cnt5"] == 2
    assert d["status"] == STATUS_OK
    assert compute_student([], []).as_dict()["final_score"] is None


def test_credit_average_added_to_final_score():
    r = compute_student([4, 5, 4, 4], [5, 4], credit_grades=[5])
    assert r.n_regular == 4 and r.n_final == 2 and r.n_credit == 1
    assert r.avg_regular == Decimal("4.25") and r.avg_final == Decimal("4.50")
    assert r.avg_credit == Decimal("5.00")
    # база (4.25 + 4.50) / 2 = 4.375 -> 4.4; итог = 4.4 + 5.0 = 9.4
    assert r.final_score == Decimal("9.4")
    assert r.status == STATUS_OK
    # зачёты не входят в счётчики 2/3/4/5
    assert (r.cnt2, r.cnt3, r.cnt4, r.cnt5) == (0, 0, 4, 2)


def test_credit_added_without_final_and_rounded_average():
    r = compute_student([5, 4, 4], [], credit_grades=[4, 5])
    assert r.status == STATUS_NO_FINAL
    assert r.avg_regular == Decimal("4.33")
    assert r.avg_credit == Decimal("4.50")
    # база round(4.33, 1) = 4.3; итог 4.3 + 4.5 = 8.8
    assert r.final_score == Decimal("8.8")


def test_credit_only_student():
    r = compute_student([], [], credit_grades=[5, 4])
    assert r.status == STATUS_CREDIT_ONLY
    assert r.avg_credit == Decimal("4.50")
    assert r.final_score == Decimal("4.5")
    d = r.as_dict()
    assert d["avg_credit"] == 4.5 and d["n_credit"] == 2
    assert d["credit_counts"][4] == 1 and d["credit_counts"][5] == 1


def test_no_credit_keeps_old_behaviour():
    r = compute_student([4, 5, 4, 4], [5, 4])
    assert r.n_credit == 0 and r.avg_credit is None
    assert r.final_score == Decimal("4.4")
