"""Ансамбль OCR-моделей: один и тот же вопрос к двум (и более) моделям.

Ответы приводятся к единому формату (``canonicalize_result``) и сравниваются по
ячейкам: студенты сопоставляются по номеру из «№ п/п» (иначе по ФИО, иначе по
порядку строк), колонки — по col_idx. Ведущая модель — первая в списке: её
оценки попадают в таблицу как основной вариант. Если проверочные модели
дают другой ответ, расхождение помечается ``conflict=True``: вариант ведущей
модели остаётся в таблице, а варианты проверочных показываются под ячейкой
с кнопками «Подтвердить»/«Отклонить».
"""
from __future__ import annotations

import inspect
import unicodedata
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Sequence

from app.ocr.base import (
    OcrAdapter,
    OcrCell,
    OcrColumn,
    OcrError,
    OcrResult,
    OcrStudent,
    canonicalize_result,
)
from app.parsing.normalize import REASON_ABSENCE, normalize_cell


def _invoke_recognize(
    adapter: Any, image_path: str | Path, layout: Any | None, progress: Any | None
) -> OcrResult:
    """Вызвать ``recognize`` адаптера, передав ``progress``, если он поддерживается."""
    if progress is not None:
        try:
            params = inspect.signature(adapter.recognize).parameters
            if "progress" in params or any(
                p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
            ):
                return adapter.recognize(image_path, layout=layout, progress=progress)
        except (TypeError, ValueError):
            pass
    return adapter.recognize(image_path, layout=layout)


def _model_label(adapter: Any, index: int) -> str:
    label = getattr(adapter, "label", None)
    if label:
        return str(label)
    model = getattr(adapter, "model", None)
    if model:
        return str(model)
    return f"{getattr(adapter, 'name', 'model')}-{index + 1}"


def _norm_name(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower().replace("ё", "е")
    s = "".join(ch for ch in s if ch.isalnum() or ch.isspace())
    return " ".join(s.split())


def _row_keys(res: OcrResult, strategy: str) -> dict[int, Any]:
    """row_idx -> ключ строки для сопоставления между моделями."""
    out: dict[int, Any] = {}
    for s in res.students:
        if strategy == "number" and s.number is not None:
            out[s.row_idx] = ("num", s.number)
        elif strategy == "name" and (s.full_name_raw or "").strip():
            out[s.row_idx] = ("name", _norm_name(s.full_name_raw))
        else:
            out[s.row_idx] = ("row", s.row_idx)
    return out


def _overlap(a: dict[int, Any], b: dict[int, Any]) -> float:
    va, vb = set(a.values()), set(b.values())
    if not va or not vb:
        return 0.0
    return len(va & vb) / min(len(va), len(vb))


def _choose_strategy(results: list[tuple[str, OcrResult]]) -> str:
    """number (по № п/п) -> name (по ФИО) -> row (по порядку строк)."""
    for strategy in ("number", "name"):
        maps = [_row_keys(r, strategy) for _, r in results]
        ok = all(
            _overlap(maps[i], maps[j]) >= 0.6
            for i in range(len(maps))
            for j in range(i + 1, len(maps))
        )
        if ok:
            return strategy
    return "row"


def _cell_signature(cell: OcrCell | None, is_final: bool) -> tuple[tuple[int, ...], str]:
    """Что сравниваем между моделями: нормализованные оценки + маркер «нб».

    «4+» и «4» дают одинаковую сигнатуру (для расчёта это одна и та же оценка),
    а «нб» и пустая ячейка — разные (важно для бейджа пропусков).
    """
    if cell is None:
        return ((), "")
    parsed = normalize_cell(cell.raw_text, is_final=is_final, min_confidence=0.0)
    marker = "nb" if parsed.reason == REASON_ABSENCE else ""
    return (tuple(sorted(parsed.values)), marker)


def _best_cell(cells_with: list[tuple[str, OcrCell]]) -> tuple[str, OcrCell]:
    """Основной вариант всегда от ведущей модели — первой в списке.

    Остальные модели (проверочные) равноправно попадают в ``candidates``.
    """
    return cells_with[0]


def merge_results(
    results: list[tuple[str, OcrResult]],
) -> tuple[OcrResult, dict[str, Any]]:
    """Слить ответы нескольких моделей в один ``OcrResult``.

    Возвращает ``(merged, meta)``, где ``meta`` содержит ``models``, ``strategy``,
    ``conflicts`` (ячейки с расхождениями и вариантами) и ``column_conflicts``
    (расхождения в признаке «итоговая колонка»).
    """
    norm = [(m, canonicalize_result(r)) for m, r in results]
    models = [m for m, _ in norm]
    strategy = _choose_strategy(norm)

    # ---- колонки: объединение по col_idx, признак итоговой — из первой модели
    col_ids: list[int] = []
    for _, r in norm:
        for c in r.columns:
            if c.col_idx not in col_ids:
                col_ids.append(c.col_idx)
    col_ids.sort()
    merged_cols: list[OcrColumn] = []
    column_conflicts: list[dict[str, Any]] = []
    col_final: dict[int, bool] = {}
    for idx in col_ids:
        flags: dict[str, bool] = {}
        chosen: OcrColumn | None = None
        for m, r in norm:
            c = next((c for c in r.columns if c.col_idx == idx), None)
            if c is not None:
                flags[m] = bool(c.is_final)
                if chosen is None:
                    chosen = c
        assert chosen is not None
        col_final[idx] = bool(chosen.is_final)
        merged_cols.append(
            OcrColumn(
                col_idx=idx,
                header_raw=chosen.header_raw,
                topic=chosen.topic,
                is_final=bool(chosen.is_final),
                date=chosen.date,
                bbox=chosen.bbox,
            )
        )
        if len(set(flags.values())) > 1:
            column_conflicts.append({"col_idx": idx, "flags": flags})

    # ---- студенты: объединение строк по выбранной стратегии
    row_maps = [_row_keys(r, strategy) for _, r in norm]
    ordered_keys: list[Any] = []
    students_by_key: dict[Any, list[OcrStudent]] = defaultdict(list)
    for (m, r), rmap in zip(norm, row_maps):
        for s in r.students:
            k = rmap.get(s.row_idx, ("row", s.row_idx))
            if k not in ordered_keys:
                ordered_keys.append(k)
            students_by_key[k].append(s)
    key_to_row = {k: i for i, k in enumerate(ordered_keys)}
    merged_students: list[OcrStudent] = []
    for k in ordered_keys:
        cands = students_by_key.get(k, [])
        number = next((s.number for s in cands if s.number is not None), None)
        name = next((s.full_name_raw for s in cands if (s.full_name_raw or "").strip()), "")
        merged_students.append(OcrStudent(row_idx=key_to_row[k], number=number, full_name_raw=name))

    # ---- ячейки: объединение по (строка, колонка) и сравнение сигнатур
    cell_maps: list[dict[tuple[Any, int], OcrCell]] = []
    for rmap, (_, r) in zip(row_maps, norm):
        d: dict[tuple[Any, int], OcrCell] = {}
        for c in r.cells:
            k = (rmap.get(c.row_idx, ("row", c.row_idx)), c.col_idx)
            d[k] = c
        cell_maps.append(d)
    all_keys = sorted(
        {k for d in cell_maps for k in d},
        key=lambda k: (key_to_row.get(k[0], 10**6), k[1]),
    )

    merged_cells: list[OcrCell] = []
    conflicts: list[dict[str, Any]] = []
    for rk, col_idx in all_keys:
        new_row = key_to_row[rk]
        is_final = col_final.get(col_idx, False)
        present: list[tuple[str, OcrCell | None]] = [
            (m, d.get((rk, col_idx))) for (m, _), d in zip(norm, cell_maps)
        ]
        sigs = {_cell_signature(c, is_final) for _, c in present}
        cells_with = [(m, c) for m, c in present if c is not None]

        if len(sigs) == 1 and cells_with:
            _, best = _best_cell(cells_with)
            merged_cells.append(
                OcrCell(
                    row_idx=new_row, col_idx=col_idx, raw_text=best.raw_text,
                    confidence=best.confidence, is_final=is_final, bbox=best.bbox,
                )
            )
            continue

        # Расхождение: сохраняем варианты всех моделей (включая «пусто»).
        # ``primary`` отмечает вариант ведущей модели (первой) — он уже в таблице,
        # остальные варианты UI показывает как предложение проверочной модели.
        candidates: list[dict[str, Any]] = []
        for pos, (m, c) in enumerate(present):
            is_primary = pos == 0
            if c is None:
                candidates.append(
                    {"model": m, "raw_text": "", "values": [], "confidence": None,
                     "bbox": None, "primary": is_primary}
                )
            else:
                parsed = normalize_cell(c.raw_text, is_final=is_final, min_confidence=0.0)
                candidates.append(
                    {
                        "model": m,
                        "raw_text": c.raw_text,
                        "values": list(parsed.values),
                        "confidence": c.confidence,
                        "bbox": list(c.bbox) if c.bbox else None,
                        "primary": is_primary,
                    }
                )
        # В таблицу попадает только вариант ведущей модели (даже если его нет).
        primary = present[0][1]
        raw_text = primary.raw_text if primary is not None else ""
        conf = primary.confidence if primary is not None else None
        bbox = primary.bbox if primary is not None else None
        merged_cells.append(
            OcrCell(
                row_idx=new_row, col_idx=col_idx, raw_text=raw_text, confidence=conf,
                is_final=is_final, bbox=bbox, conflict=True, candidates=candidates,
            )
        )
        conflicts.append({"row_idx": new_row, "col_idx": col_idx, "candidates": candidates})

    merged = OcrResult(
        engine=norm[0][1].engine, columns=merged_cols, students=merged_students, cells=merged_cells
    )
    meta = {
        "models": models,
        "strategy": strategy,
        "conflicts": conflicts,
        "column_conflicts": column_conflicts,
    }
    return merged, meta


class EnsembleOcr:
    """OCR-адаптер, опрашивающий несколько моделей и сравнивающий ответы."""

    def __init__(self, adapters: Sequence[OcrAdapter], *, name: str | None = None) -> None:
        self.adapters = list(adapters)
        if not self.adapters:
            raise ValueError("EnsembleOcr: нужен хотя бы один адаптер")
        self.name = name or getattr(self.adapters[0], "name", "ensemble")
        self.models = [_model_label(a, i) for i, a in enumerate(self.adapters)]

    def _run_one(self, index: int, image_path: str | Path, layout: Any | None, progress: Any | None = None):
        adapter = self.adapters[index]
        child_progress = progress
        if progress is not None and len(self.adapters) > 1:
            label = self.models[index]

            def child_progress(stage: str, detail: str = "", _label: str = label) -> None:
                # В ансамбле общий этап ведёт сам EnsembleOcr; от моделей берём только повторы.
                if stage == "retry":
                    progress(stage, f"{_label}: {detail}")
        try:
            return index, _invoke_recognize(adapter, image_path, layout, child_progress), None
        except Exception as exc:  # noqa: BLE001 - ошибку одной модели показываем как предупреждение
            return index, None, exc

    def recognize(
        self,
        image_path: str | Path,
        *,
        layout: Any | None = None,
        progress: Any | None = None,
    ) -> OcrResult:
        total = len(self.adapters)
        if total == 1:
            if progress is not None:
                progress("ocr", f"модель 1 из 1: {self.models[0]}")
            outcomes = [self._run_one(0, image_path, layout, progress)]
        else:
            done: list[int] = []
            if progress is not None:
                progress("ensemble", f"0 из {total}: {', '.join(self.models)}")
            with ThreadPoolExecutor(max_workers=total) as pool:
                futures = [
                    pool.submit(self._run_one, i, image_path, layout, progress)
                    for i in range(total)
                ]
                for fut in as_completed(futures):
                    index, _res, _exc = fut.result()
                    done.append(index)
                    if progress is not None:
                        progress(
                            "ensemble",
                            f"ответили {len(done)} из {total}: {self.models[index]}",
                        )
                outcomes = [f.result() for f in futures]
        outcomes.sort(key=lambda o: o[0])

        results: list[tuple[str, OcrResult]] = []
        failed: list[dict[str, str]] = []
        for index, res, exc in outcomes:
            label = self.models[index]
            if exc is not None or res is None:
                failed.append({"model": label, "error": str(exc)})
            else:
                results.append((label, res))

        if not results:
            details = "; ".join(f"{f['model']}: {f['error']}" for f in failed)
            raise OcrError(f"Ни одна модель не смогла распознать фото: {details}")

        if len(results) == 1:
            model, res = results[0]
            raw = res.raw if isinstance(res.raw, dict) else {}
            res.raw = {
                "model": model,
                "content": raw.get("content"),
                "parsed": raw.get("parsed"),
                "preprocess": raw.get("preprocess"),
                "ensemble": {
                    "models": self.models,
                    "used": [model],
                    "failed": failed,
                    "conflicts": [],
                    "column_conflicts": [],
                    "strategy": None,
                },
            }
            return res

        if progress is not None:
            progress("merge", f"сверка ответов моделей ({len(results)})")
        merged, meta = merge_results(results)
        meta["failed"] = failed
        meta["used"] = [m for m, _ in results]
        merged.engine = "ensemble"
        merged.raw = {"ensemble": meta, "models": {m: r.raw for m, r in results}}
        return merged


__all__ = ["EnsembleOcr", "merge_results"]
