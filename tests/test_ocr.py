"""Тесты OCR-адаптеров: разбор JSON VLM, stub sidecar."""
from __future__ import annotations

import json

import pytest

from app.ocr import StubOcrAdapter, parse_vlm_json
from app.ocr.stub import sidecar_path

SAMPLE = {
    "columns": [
        {"col_idx": 0, "header_raw": "", "is_final": False},
        {"col_idx": 1, "header_raw": "Итоговая", "is_final": True},
    ],
    "students": [
        {"row_idx": 0, "number": 1, "full_name_raw": "1. Багомедов Виталий Витальевич"},
        {"row_idx": 1, "full_name_raw": "2. Далгатова Марьям Магомедовна"},
    ],
    "cells": [
        {"row_idx": 0, "col_idx": 0, "raw_text": "4+", "confidence": 0.92, "bbox": [10, 20, 30, 40]},
        {"row_idx": 0, "col_idx": 1, "raw_text": "5", "confidence": 0.8},
        {"row_idx": 1, "col_idx": 0, "raw_text": "нб", "confidence": "0.7"},
    ],
}


def test_parse_vlm_json_plain_and_fenced():
    for payload in (
        json.dumps(SAMPLE),
        "```json\n" + json.dumps(SAMPLE) + "\n```",
        "Вот результат:\n" + json.dumps(SAMPLE) + "\nГотово.",
    ):
        res = parse_vlm_json(payload)
        assert res.engine == "vlm"
        assert [c.col_idx for c in res.columns] == [0, 1]
        assert res.columns[1].is_final is True
        assert res.students[0].number == 1
        assert res.students[1].number == 2  # номер вытащен из ФИО
        assert res.cells[0].raw_text == "4+"
        assert res.cells[0].confidence == pytest.approx(0.92)
        assert res.cells[0].bbox == (10, 20, 30, 40)
        assert res.cells[2].confidence == pytest.approx(0.7)


def test_parse_vlm_json_skips_broken_cells_and_sorts():
    data = {
        "columns": [{"col_idx": 2, "is_final": False}, {"col_idx": 0, "is_final": True}],
        "students": [{"row_idx": 1, "full_name_raw": "Б"}, {"row_idx": 0, "full_name_raw": "А"}],
        "cells": [
            {"row_idx": 0, "col_idx": 0, "raw_text": "4"},
            {"row_idx": "x", "col_idx": 1, "raw_text": "5"},  # без row_idx — пропуск
            {"row_idx": 0, "raw_text": "5"},  # без col_idx — пропуск
        ],
    }
    res = parse_vlm_json(data)
    assert [c.col_idx for c in res.columns] == [0, 2]
    assert [s.row_idx for s in res.students] == [0, 1]
    assert len(res.cells) == 1


def test_parse_vlm_json_raises_on_garbage():
    with pytest.raises(ValueError):
        parse_vlm_json("совсем не json")


def test_stub_adapter_reads_sidecar(tmp_path):
    photo = tmp_path / "photo.jpg"
    photo.write_bytes(b"fake")
    assert not sidecar_path(photo).exists()

    # Без sidecar — пустой результат.
    empty = StubOcrAdapter().recognize(photo)
    assert empty.engine == "stub" and not empty.students and not empty.cells

    sidecar_path(photo).write_text(json.dumps(SAMPLE, ensure_ascii=False), encoding="utf-8")
    res = StubOcrAdapter().recognize(photo)
    assert len(res.students) == 2
    assert res.columns[1].is_final is True
