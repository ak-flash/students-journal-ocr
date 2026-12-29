"""Сравнение отчёта распознавания с ручным эталоном (по счётчикам оценок).

Метрики:
* ``grade_accuracy`` — доля совпавших количеств оценок: по каждому студенту
  сравниваются все поля-счётчики (обычные 2–5, «нб», итоговые 2–5);
* ``final_accuracy`` — доля верных итогов: совпадение ``final_score`` (до 1 знака);
* ``avg_final_accuracy`` — совпадение средней по итоговым (до 2 знаков);
* ``avg_regular_accuracy`` — совпадение средней по обычным (до 2 знаков).
"""
from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

COUNT_FIELDS = ("reg2", "reg3", "reg4", "reg5", "reg_nb", "fin2", "fin3", "fin4", "fin5")


def _norm_name(name: str | None) -> str:
    s = re.sub(r"^\s*\d+\s*[.)]?\s*", "", (name or "").strip().lower())
    s = s.replace("ё", "е")
    return re.sub(r"\s+", " ", s)


def _match_students(ref_rows: list[dict], cand_rows: list[dict]) -> list[tuple[dict, dict]]:
    """Сопоставить студентов: по номеру, если он есть у обоих, иначе по ФИО."""
    cand_by_num = {r["number"]: r for r in cand_rows if r.get("number") is not None}
    cand_by_name = {_norm_name(r.get("full_name")): r for r in cand_rows}
    used: set[int] = set()
    pairs: list[tuple[dict, dict]] = []
    for rr in ref_rows:
        cand = None
        if rr.get("number") is not None:
            cand = cand_by_num.get(rr["number"])
        if cand is None:
            cand = cand_by_name.get(_norm_name(rr.get("full_name")))
        if cand is not None and id(cand) not in used:
            used.add(id(cand))
            pairs.append((rr, cand))
    return pairs


def _counts(row: dict[str, Any]) -> dict[str, int]:
    return {k: int(row.get(k, 0) or 0) for k in COUNT_FIELDS}


def _decimal(value: Any, quantum: str) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return Decimal(int(value))
    return Decimal(str(value)).quantize(Decimal(quantum), rounding=ROUND_HALF_UP)


def _same_score(a: Any, b: Any, quantum: str) -> bool:
    """Сравнить числовые оценки как Decimal с нужной точностью (не float ==)."""
    da, db = _decimal(a, quantum), _decimal(b, quantum)
    return da == db


def compare_reports(reference: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    ref_rows = reference.get("rows", [])
    cand_rows = candidate.get("rows", [])
    pairs = _match_students(ref_rows, cand_rows)

    grade_matched = grade_total = 0
    final_matched = final_total = 0
    avg_final_matched = 0
    avg_regular_matched = 0
    details: list[dict[str, Any]] = []

    for rr, cc in pairs:
        ref_counts, cand_counts = _counts(rr), _counts(cc)
        m = sum(1 for k in COUNT_FIELDS if ref_counts[k] == cand_counts[k])
        t = len(COUNT_FIELDS)
        grade_matched += m
        grade_total += t

        final_total += 1
        final_ok = _same_score(rr.get("final_score"), cc.get("final_score"), "0.1")
        if final_ok:
            final_matched += 1
        avg_final_ok = _same_score(rr.get("avg_final"), cc.get("avg_final"), "0.01")
        if avg_final_ok:
            avg_final_matched += 1
        avg_regular_ok = _same_score(rr.get("avg_regular"), cc.get("avg_regular"), "0.01")
        if avg_regular_ok:
            avg_regular_matched += 1

        details.append({
            "number": rr.get("number"),
            "full_name": rr.get("full_name"),
            "ref_final": rr.get("final_score"),
            "cand_final": cc.get("final_score"),
            "final_ok": final_ok,
            "ref_counts": ref_counts,
            "cand_counts": cand_counts,
            "counts_matched": m,
            "counts_total": t,
            "avg_final_ok": avg_final_ok,
            "avg_regular_ok": avg_regular_ok,
        })

    return {
        "students_ref": len(ref_rows),
        "students_cand": len(cand_rows),
        "students_matched": len(pairs),
        "grades_total": grade_total,
        "grades_matched": grade_matched,
        "grade_accuracy": round(grade_matched / grade_total, 4) if grade_total else None,
        "final_total": final_total,
        "final_matched": final_matched,
        "final_accuracy": round(final_matched / final_total, 4) if final_total else None,
        "avg_final_matched": avg_final_matched,
        "avg_final_accuracy": round(avg_final_matched / final_total, 4) if final_total else None,
        "avg_regular_matched": avg_regular_matched,
        "avg_regular_accuracy": round(avg_regular_matched / final_total, 4) if final_total else None,
        "details": details,
    }
