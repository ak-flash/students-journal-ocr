"""Чистая логика расчёта итогов (без БД, OCR и файлов).

Правила (раздел 1 плана)
------------------------
* ``regular_grades`` — целые оценки за занятия (1..5), кроме колонок «Итоговая»/«Зачёт».
* ``final_grades``   — целые оценки из колонок «Итоговая»/``Concluding`` (2..5).
* ``credit_grades``  — целые оценки из колонок «Зачёт» (1..5).
* ``avg_regular = round(sum(regular) / n_regular, 2)``
* ``avg_final   = round(sum(final)   / n_final,   2)``
* ``avg_credit  = round(sum(credit)  / n_credit,  2)``
* ``итог = round((avg_regular + avg_final) / 2, 1)`` — среднее **уже округлённых**
  значений; затем к нему прибавляется ``avg_credit`` (если зачёты есть):
  ``итог = round(итог + avg_credit, 1)``.
* Нет итоговых  -> ``итог = round(avg_regular, 1)``, статус ``no_final``.
* Нет обычных   -> ``итог = round(avg_final, 1)``, статус ``no_regular``.
* Нет обычных и итоговых, но есть зачёты -> ``итог = round(avg_credit, 1)``,
  статус ``credit_only``.
* Нет оценок    -> ``итог = None``, статус ``no_data``.

Округление — математическое (ROUND_HALF_UP, «как в школе»): 4.25 -> 4.3, а не 4.2
(банковское округление Python ``round``). Расчёт идёт через ``Decimal``, поэтому
нет артефактов двоичной арифметики.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Iterable, Mapping

# Допустимые диапазоны оценок.
REGULAR_MIN, REGULAR_MAX = 1, 5
FINAL_MIN, FINAL_MAX = 2, 5
CREDIT_MIN, CREDIT_MAX = 1, 5

# Статусы студента.
STATUS_OK = "ok"
STATUS_NO_FINAL = "no_final"
STATUS_NO_REGULAR = "no_regular"
STATUS_NO_DATA = "no_data"
STATUS_CREDIT_ONLY = "credit_only"

_AVG_QUANT = Decimal("0.01")
_SCORE_QUANT = Decimal("0.1")


def _round_avg(total: int, n: int) -> Decimal:
    """Среднее, округлённое до 2 знаков (ROUND_HALF_UP)."""
    return (Decimal(total) / Decimal(n)).quantize(_AVG_QUANT, rounding=ROUND_HALF_UP)


def _round_score(value: Decimal) -> Decimal:
    """Итог, округлённый до 1 знака (ROUND_HALF_UP)."""
    return value.quantize(_SCORE_QUANT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class StudentResult:
    n_regular: int
    n_final: int
    avg_regular: Decimal | None
    avg_final: Decimal | None
    final_score: Decimal | None
    cnt2: int
    cnt3: int
    cnt4: int
    cnt5: int
    n_credit: int = 0
    avg_credit: Decimal | None = None
    regular_nb: int = 0
    regular_counts: dict[int, int] = field(default_factory=dict)
    final_counts: dict[int, int] = field(default_factory=dict)
    credit_counts: dict[int, int] = field(default_factory=dict)
    status: str = STATUS_NO_DATA
    no_final: bool = False
    invalid_regular: tuple[int, ...] = ()
    invalid_final: tuple[int, ...] = ()
    invalid_credit: tuple[int, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        """Сериализация для JSON/API: Decimal -> float/str."""
        d = asdict(self)
        d["avg_regular"] = None if self.avg_regular is None else float(self.avg_regular)
        d["avg_final"] = None if self.avg_final is None else float(self.avg_final)
        d["avg_credit"] = None if self.avg_credit is None else float(self.avg_credit)
        d["final_score"] = None if self.final_score is None else float(self.final_score)
        d["invalid_regular"] = list(self.invalid_regular)
        d["invalid_final"] = list(self.invalid_final)
        d["invalid_credit"] = list(self.invalid_credit)
        return d


def compute_student(
    regular_grades: Iterable[int] = (),
    final_grades: Iterable[int] = (),
    *,
    credit_grades: Iterable[int] = (),
    count_finals_in_histogram: bool = True,
) -> StudentResult:
    """Рассчитать итоги одного студента.

    ``credit_grades`` — оценки из колонок «Зачёт»: в средние обычных/итоговых
    не входят, считаются отдельно (``avg_credit``) и прибавляются к итогу.

    ``count_finals_in_histogram`` управляет только счётчиками 2/3/4/5:
    по умолчанию они считаются по всем целым оценкам строки (обычные + итоговые),
    при ``False`` — только по обычным. Разбивка ``regular_counts``/``final_counts``
    всегда раздельная. Зачёты в счётчики 2/3/4/5 не входят.
    """
    regular: list[int] = []
    invalid_regular: list[int] = []
    for g in regular_grades:
        if isinstance(g, bool) or not isinstance(g, int):
            raise TypeError(f"Оценка должна быть int, получено {type(g).__name__}: {g!r}")
        if REGULAR_MIN <= g <= REGULAR_MAX:
            regular.append(g)
        else:
            invalid_regular.append(g)

    final: list[int] = []
    invalid_final: list[int] = []
    for g in final_grades:
        if isinstance(g, bool) or not isinstance(g, int):
            raise TypeError(f"Оценка должна быть int, получено {type(g).__name__}: {g!r}")
        if FINAL_MIN <= g <= FINAL_MAX:
            final.append(g)
        else:
            invalid_final.append(g)

    credit: list[int] = []
    invalid_credit: list[int] = []
    for g in credit_grades:
        if isinstance(g, bool) or not isinstance(g, int):
            raise TypeError(f"Оценка должна быть int, получено {type(g).__name__}: {g!r}")
        if CREDIT_MIN <= g <= CREDIT_MAX:
            credit.append(g)
        else:
            invalid_credit.append(g)

    n_regular, n_final, n_credit = len(regular), len(final), len(credit)

    avg_regular = _round_avg(sum(regular), n_regular) if n_regular else None
    avg_final = _round_avg(sum(final), n_final) if n_final else None
    avg_credit = _round_avg(sum(credit), n_credit) if n_credit else None

    base_score: Decimal | None
    if avg_regular is not None and avg_final is not None:
        base_score = _round_score((avg_regular + avg_final) / Decimal(2))
        status = STATUS_OK
    elif avg_regular is not None:
        base_score = _round_score(avg_regular)
        status = STATUS_NO_FINAL
    elif avg_final is not None:
        base_score = _round_score(avg_final)
        status = STATUS_NO_REGULAR
    else:
        base_score = None
        status = STATUS_NO_DATA

    if base_score is not None:
        final_score: Decimal | None = (
            _round_score(base_score + avg_credit) if avg_credit is not None else base_score
        )
    elif avg_credit is not None:
        final_score = _round_score(avg_credit)
        status = STATUS_CREDIT_ONLY
    else:
        final_score = None

    regular_counts = {g: regular.count(g) for g in range(1, 6)}
    final_counts = {g: final.count(g) for g in range(1, 6)}
    credit_counts = {g: credit.count(g) for g in range(1, 6)}
    histogram_source = regular + final if count_finals_in_histogram else regular
    cnt = {g: histogram_source.count(g) for g in range(1, 6)}

    return StudentResult(
        n_regular=n_regular,
        n_final=n_final,
        avg_regular=avg_regular,
        avg_final=avg_final,
        final_score=final_score,
        cnt2=cnt[2],
        cnt3=cnt[3],
        cnt4=cnt[4],
        cnt5=cnt[5],
        n_credit=n_credit,
        avg_credit=avg_credit,
        regular_counts=regular_counts,
        final_counts=final_counts,
        credit_counts=credit_counts,
        status=status,
        no_final=n_final == 0,
        invalid_regular=tuple(invalid_regular),
        invalid_final=tuple(invalid_final),
        invalid_credit=tuple(invalid_credit),
    )


def _expand_counts(counts: Mapping[int, int] | None, *, label: str) -> list[int]:
    """Развернуть счётчик ``{оценка: количество}`` в список оценок."""
    grades: list[int] = []
    for value, n in (counts or {}).items():
        if isinstance(n, bool) or not isinstance(n, int) or n < 0:
            raise ValueError(f"Некорректное количество оценок {label}[{value}]: {n!r}")
        grades.extend([int(value)] * n)
    return grades


def compute_from_counts(
    regular_counts: Mapping[int, int] | None = None,
    final_counts: Mapping[int, int] | None = None,
    *,
    regular_nb: int = 0,
    credit_grades: Iterable[int] = (),
) -> StudentResult:
    """Рассчитать итоги по количеству оценок (источник истины — счётчики).

    ``regular_counts`` — ``{оценка: количество}`` для обычных (2–5);
    ``final_counts`` — то же для итоговых (2–5);
    ``regular_nb`` — количество «нб» (пропусков) среди обычных — в средние не входит;
    ``credit_grades`` — оценки зачётов, как в :func:`compute_student`.
    """
    if isinstance(regular_nb, bool) or not isinstance(regular_nb, int) or regular_nb < 0:
        raise ValueError(f"Некорректное количество «нб»: {regular_nb!r}")
    regular = _expand_counts(regular_counts, label="regular")
    final = _expand_counts(final_counts, label="final")
    result = compute_student(regular, final, credit_grades=credit_grades)
    return replace(result, regular_nb=regular_nb)


def compute_from_items(
    items: Iterable[tuple[int, bool]],
    *,
    count_finals_in_histogram: bool = True,
) -> StudentResult:
    """``items`` — пары ``(value, is_final)``."""
    regular: list[int] = []
    final: list[int] = []
    for value, is_final in items:
        (final if is_final else regular).append(value)
    return compute_student(
        regular, final, count_finals_in_histogram=count_finals_in_histogram
    )


def compute_journal(
    records: Mapping[Any, tuple[Iterable[int], Iterable[int]]],
    *,
    count_finals_in_histogram: bool = True,
) -> dict[Any, StudentResult]:
    """Пересчёт всех студентов: ``{student_id: (regular, final)}`` -> ``{student_id: result}``."""
    return {
        sid: compute_student(
            reg, fin, count_finals_in_histogram=count_finals_in_histogram
        )
        for sid, (reg, fin) in records.items()
    }
