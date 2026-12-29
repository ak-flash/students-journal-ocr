"""Stub-адаптер: берёт результат из sidecar-файла ``<photo>.ocr.json``.

Нужен для демо/тестов без GPU и моделей: рядом с фото кладётся JSON того же
формата, что возвращает VLM, и пайплайн работает как с настоящим OCR.
Если sidecar-файла нет — возвращает пустой результат.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.ocr.base import OcrResult, parse_vlm_json


def sidecar_path(image_path: str | Path) -> Path:
    p = Path(image_path)
    return p.with_name(p.stem + ".ocr.json")


class StubOcrAdapter:
    name = "stub"

    def __init__(self, sidecar: str | Path | None = None) -> None:
        self.sidecar = Path(sidecar) if sidecar else None

    def recognize(self, image_path: str | Path, *, layout: Any | None = None) -> OcrResult:
        path = self.sidecar or sidecar_path(image_path)
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            return parse_vlm_json(data, engine=self.name)
        return OcrResult(engine=self.name)
