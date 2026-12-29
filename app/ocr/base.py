"""Общий интерфейс OCR-адаптеров и типы результата распознавания.

Любой движок (внешний OpenAI-совместимый API, stub) возвращает ``OcrResult``:
колонки (с признаком ``is_final``), студентов и ячейки с сырым текстом,
confidence и bbox. Сырьё всегда сохраняется в БД — правки делает человек.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Protocol, runtime_checkable


class OcrError(RuntimeError):
    """Ошибка OCR-движка (недоступен провайдер, невалидный ответ и т.п.)."""


@dataclass
class OcrColumn:
    col_idx: int
    header_raw: str = ""
    topic: str = ""
    is_final: bool = False
    date: date | None = None
    bbox: tuple[int, int, int, int] | None = None  # x, y, w, h


@dataclass
class OcrStudent:
    row_idx: int
    number: int | None = None
    full_name_raw: str = ""


@dataclass
class OcrCell:
    row_idx: int
    col_idx: int
    raw_text: str = ""
    confidence: float | None = None
    is_final: bool | None = None
    bbox: tuple[int, int, int, int] | None = None  # x, y, w, h
    # Расхождение моделей (ансамбль): True + список вариантов от каждой модели.
    conflict: bool = False
    candidates: list[dict[str, Any]] | None = None


@dataclass
class OcrResult:
    engine: str
    columns: list[OcrColumn] = field(default_factory=list)
    students: list[OcrStudent] = field(default_factory=list)
    cells: list[OcrCell] = field(default_factory=list)
    raw: Any = None

    def to_dict(self) -> dict:
        def box(b):
            return list(b) if b else None

        return {
            "engine": self.engine,
            "columns": [
                {"col_idx": c.col_idx, "header_raw": c.header_raw, "topic": c.topic,
                 "is_final": c.is_final, "date": c.date.isoformat() if c.date else None, "bbox": box(c.bbox)}
                for c in self.columns
            ],
            "students": [
                {"row_idx": s.row_idx, "number": s.number, "full_name_raw": s.full_name_raw}
                for s in self.students
            ],
            "cells": [
                {"row_idx": c.row_idx, "col_idx": c.col_idx, "raw_text": c.raw_text,
                 "confidence": c.confidence, "is_final": c.is_final, "bbox": box(c.bbox),
                 "conflict": c.conflict, "candidates": c.candidates}
                for c in self.cells
            ],
        }


@runtime_checkable
class OcrAdapter(Protocol):
    name: str

    def recognize(self, image_path: str | Path, *, layout: Any | None = None) -> OcrResult:
        ...


# --------------------------------------------------------------------------- #
# Разбор JSON, который вернула VLM
# --------------------------------------------------------------------------- #

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def extract_json_object(text: str) -> dict:
    """Вытащить JSON-объект из ответа модели (снимает ```-обёртку и мусор)."""
    if isinstance(text, dict):
        return text
    s = (text or "").strip()
    m = _FENCE_RE.search(s)
    if m:
        s = m.group(1).strip()
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    # Ищем самый внешний {...}.
    start = s.find("{")
    end = s.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(s[start:end + 1])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    raise ValueError("Ответ OCR не является JSON-объектом")


def _norm_bbox(v: Any) -> tuple[int, int, int, int] | None:
    """Привести bbox к ``(x, y, w, h)``. Принимает [x,y,w,h] и [x0,y0,x1,y1]."""
    if v is None:
        return None
    if isinstance(v, dict):
        v = [v.get("x"), v.get("y"), v.get("w", v.get("width")), v.get("h", v.get("height"))]
    if not isinstance(v, (list, tuple)) or len(v) != 4:
        return None
    try:
        x, y, a, b = (int(round(float(t))) for t in v)
    except (TypeError, ValueError):
        return None
    # Если это похоже на [x0,y0,x1,y1] (x1 > x и y1 > y — но и w,h тоже так выглядят).
    # Различаем по флагу "x2"/"y2" в dict; для списка считаем формат [x, y, w, h].
    if x < 0 or y < 0:
        x, y = max(0, x), max(0, y)
    return x, y, max(0, a), max(0, b)


def _to_int(v: Any, default: int | None = None) -> int | None:
    if v is None:
        return default
    try:
        return int(v)
    except (TypeError, ValueError):
        m = re.search(r"-?\d+", str(v))
        return int(m.group()) if m else default


def _to_conf(v: Any) -> float | None:
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f > 1.0 and f <= 100.0:
        f = f / 100.0
    return max(0.0, min(1.0, f))


def _validate_strict(obj: Any) -> None:
    """Строгая проверка единого формата ответа (три обязательных массива)."""
    if not isinstance(obj, dict):
        raise ValueError("Ответ OCR не является JSON-объектом")
    for key in ("columns", "students", "cells"):
        if key not in obj:
            raise ValueError(f"В JSON нет обязательного ключа {key!r}")
        if not isinstance(obj[key], list):
            raise ValueError(f"Поле {key!r} должно быть массивом")
    for i, c in enumerate(obj["cells"]):
        if not isinstance(c, dict):
            raise ValueError(f"cells[{i}] должен быть объектом")
        row_v = c.get("row_idx", c.get("student_idx", c.get("row")))
        col_v = c.get("col_idx", c.get("column_idx", c.get("col")))
        if _to_int(row_v) is None or _to_int(col_v) is None:
            raise ValueError(f"cells[{i}]: нужны целые row_idx и col_idx")
        if "raw_text" not in c and "text" not in c:
            raise ValueError(f"cells[{i}]: нет поля raw_text")
    for i, s in enumerate(obj["students"]):
        if not isinstance(s, dict):
            raise ValueError(f"students[{i}] должен быть объектом")
    for i, c in enumerate(obj["columns"]):
        if not isinstance(c, dict):
            raise ValueError(f"columns[{i}] должен быть объектом")


def parse_vlm_json(data: str | dict, *, engine: str = "vlm", strict: bool = False) -> OcrResult:
    """Превратить JSON VLM в ``OcrResult`` с валидацией индексов.

    ``strict=True`` требует единый формат ответа (ключи columns/students/cells,
    корректные ячейки) и бросает ``ValueError`` при отклонении — адаптер по этому
    сигналу делает один повтор с напоминанием о схеме.
    """
    obj = extract_json_object(data) if not isinstance(data, dict) else data
    if strict:
        _validate_strict(obj)

    columns: list[OcrColumn] = []
    for i, c in enumerate(obj.get("columns") or []):
        if not isinstance(c, dict):
            continue
        col_idx = _to_int(c.get("col_idx", c.get("index")), i)
        if col_idx is None:
            col_idx = i
        raw_header = str(c.get("header_raw") or c.get("header") or c.get("date") or "").strip()
        topic = str(c.get("topic") or "").strip()
        columns.append(
            OcrColumn(
                col_idx=col_idx,
                header_raw=raw_header,
                topic=topic,
                is_final=bool(c.get("is_final", False)),
                bbox=_norm_bbox(c.get("bbox")),
            )
        )
    columns.sort(key=lambda c: c.col_idx)

    students: list[OcrStudent] = []
    for i, s in enumerate(obj.get("students") or []):
        if not isinstance(s, dict):
            continue
        row_idx = _to_int(s.get("row_idx", s.get("index")), i)
        if row_idx is None:
            row_idx = i
        full_raw = str(s.get("full_name_raw") or s.get("full_name") or s.get("name") or "").strip()
        number = _to_int(s.get("number"))
        if number is None:
            m = re.match(r"^(\d{1,3})\s*[.)]\s*", full_raw)
            if m:
                number = int(m.group(1))
        students.append(OcrStudent(row_idx=row_idx, number=number, full_name_raw=full_raw))
    students.sort(key=lambda s: s.row_idx)

    cells: list[OcrCell] = []
    for c in obj.get("cells") or []:
        if not isinstance(c, dict):
            continue
        row_idx = _to_int(c.get("row_idx", c.get("student_idx", c.get("row"))))
        col_idx = _to_int(c.get("col_idx", c.get("column_idx", c.get("col"))))
        if row_idx is None or col_idx is None:
            continue
        is_final = c.get("is_final")
        cells.append(
            OcrCell(
                row_idx=row_idx,
                col_idx=col_idx,
                raw_text=str(c.get("raw_text", c.get("text", "")) or "").strip(),
                confidence=_to_conf(c.get("confidence")),
                is_final=None if is_final is None else bool(is_final),
                bbox=_norm_bbox(c.get("bbox")),
            )
        )

    return OcrResult(engine=engine, columns=columns, students=students, cells=cells, raw=obj)


def _conf_key(cell: OcrCell) -> float:
    return -1.0 if cell.confidence is None else float(cell.confidence)


def canonicalize_result(result: OcrResult) -> OcrResult:
    """Привести результат к единому каноническому виду.

    * колонки и студенты — по одному на индекс, отсортированы по col_idx / row_idx;
    * ячейки — уникальные по (row_idx, col_idx), отсортированы, пробелы в raw_text схлопнуты;
    * если ячейка ссылается на отсутствующую колонку/строку — они создаются, чтобы
      данные не терялись и формат был одинаковым у любого движка.
    """
    cols: dict[int, OcrColumn] = {}
    for c in result.columns:
        cols.setdefault(c.col_idx, c)
    students: dict[int, OcrStudent] = {}
    for s in result.students:
        students.setdefault(s.row_idx, s)

    cells: dict[tuple[int, int], OcrCell] = {}
    for c in result.cells:
        c.raw_text = re.sub(r"\s+", " ", (c.raw_text or "")).strip()
        key = (c.row_idx, c.col_idx)
        prev = cells.get(key)
        if prev is None or _conf_key(c) > _conf_key(prev):
            cells[key] = c
        if c.row_idx not in students:
            students[c.row_idx] = OcrStudent(row_idx=c.row_idx, number=None, full_name_raw="")
        if c.col_idx not in cols:
            cols[c.col_idx] = OcrColumn(col_idx=c.col_idx, is_final=bool(c.is_final))

    return OcrResult(
        engine=result.engine,
        columns=[cols[k] for k in sorted(cols)],
        students=[students[k] for k in sorted(students)],
        cells=[cells[k] for k in sorted(cells)],
        raw=result.raw,
    )
