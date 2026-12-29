"""Тесты внешнего OCR: OpenAI-совместимый адаптер, предобработка, ансамбль моделей."""
from __future__ import annotations

import base64
import copy
import json
from pathlib import Path

import cv2
import httpx
import numpy as np
import pytest

from app.config import Settings
from app.ocr import (
    EnsembleOcr,
    OcrCell,
    OcrColumn,
    OcrError,
    OcrResult,
    OcrStudent,
    OpenAiCompatOcr,
    ProviderConfig,
    VLM_PROMPT,
    canonicalize_result,
    get_ocr_adapter,
    group_providers,
    openai_providers,
    parse_vlm_json,
    provider_labels,
)
from app.ocr.ensemble import merge_results

ROOT = Path(__file__).resolve().parent.parent


# --------------------------------------------------------------------------- #
# Синтетическое фото журнала и вспомогательные функции
# --------------------------------------------------------------------------- #

def make_journal_image() -> np.ndarray:
    """Синтетический журнал: шапка, №, широкая колонка ФИО, пустая «Тема занятий», оценки, подпись внизу."""
    w, h = 1200, 900
    img = np.full((h, w, 3), 246, dtype=np.uint8)
    ink = (40, 40, 40)

    left, num_right, names_right, next_line = 140, 200, 480, 520
    table_top, table_bottom = 80, 760
    grade_xs = [520 + 55 * i for i in range(11)]
    right = grade_xs[-1]

    for x in [left, num_right, names_right, next_line, *grade_xs]:
        cv2.line(img, (x, table_top), (x, table_bottom), ink, 2)
    rows_top = 176
    row_h = 48
    for y in [table_top, rows_top, *[rows_top + row_h * i for i in range(1, 13)]]:
        cv2.line(img, (left, y), (right, y), ink, 2)

    cv2.putText(img, "Data", (next_line + 4, 130), cv2.FONT_HERSHEY_SIMPLEX, 0.6, ink, 2)
    for i in range(1, 10):
        cv2.putText(img, "12/09", (grade_xs[i] + 3, 120), cv2.FONT_HERSHEY_SIMPLEX, 0.38, ink, 1)
    cv2.putText(img, "Tema", (names_right + 4, 230), cv2.FONT_HERSHEY_SIMPLEX, 0.5, ink, 2)

    names = ["Bagomedov Vitaliy", "Dagatova Maryam", "Kashchieva Zaira", "Kosarev Dmitriy",
             "Kubaeva Kamila", "Magomedov Muslim", "Ponomarev Zakhar", "Sagidova Mariya",
             "Saydibegov Magomed", "Prokopyeva Valentina", "Salykova Arina", "Sidorukova Yuliya"]
    grades = ["4", "5", "3", "4+", "2", "5", "4-", "3+", "4", "5", "2", "4"]
    for r in range(12):
        y = rows_top + row_h * r + 32
        cv2.putText(img, f"{r + 1}.", (left + 12, y), cv2.FONT_HERSHEY_SIMPLEX, 0.8, ink, 2)
        cv2.putText(img, names[r], (num_right + 12, y), cv2.FONT_HERSHEY_SCRIPT_SIMPLEX, 0.95, ink, 2)
        for c in range(1, 10, 2):
            gx = grade_xs[c] + 16
            cv2.putText(img, grades[(r + c) % 12], (gx, y), cv2.FONT_HERSHEY_SIMPLEX, 0.8, ink, 2)

    cv2.putText(img, "Zav. kafedroy Ivanov I.I.", (left + 10, 870), cv2.FONT_HERSHEY_SIMPLEX, 0.9, ink, 2)
    return img


def _journal_image_path(tmp_path: Path) -> Path:
    path = tmp_path / "journal.jpg"
    cv2.imwrite(str(path), make_journal_image(), [int(cv2.IMWRITE_JPEG_QUALITY), 95])
    return path


FULL_RESPONSE = {
    "columns": [{"col_idx": 0, "is_final": False}, {"col_idx": 1, "is_final": True}],
    "students": [
        {"row_idx": 0, "number": 1, "full_name_raw": "Багомедов Виталий Витальевич"},
        {"row_idx": 1, "number": 2, "full_name_raw": "Дагатова Марьям Магомедовна"},
    ],
    "cells": [
        {"row_idx": 0, "col_idx": 0, "raw_text": "4+", "confidence": 0.9, "bbox": [520, 224, 50, 48]},
        {"row_idx": 0, "col_idx": 1, "raw_text": "5", "confidence": 0.85, "bbox": [1070, 224, 50, 48]},
        {"row_idx": 1, "col_idx": 0, "raw_text": "нб", "confidence": 0.7, "bbox": [520, 272, 50, 48]},
    ],
}


def _chat_transport(content, captured: dict, *, status: int = 200) -> httpx.MockTransport:
    text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = {k.lower(): v for k, v in request.headers.items()}
        captured["body"] = json.loads(request.content.decode("utf-8"))
        if status >= 400:
            return httpx.Response(status, json={"error": {"message": "denied"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})

    return httpx.MockTransport(handler)


def _decode_image_from_request(body: dict) -> np.ndarray:
    parts = body["messages"][0]["content"]
    url = next(p for p in parts if p["type"] == "image_url")["image_url"]["url"]
    assert url.startswith("data:image/jpeg;base64,")
    raw = base64.b64decode(url.split(",", 1)[1])
    img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    assert img is not None
    return img


def _result(
    *,
    cells: list[OcrCell] | None = None,
    students: list[OcrStudent] | None = None,
    columns: list[OcrColumn] | None = None,
) -> OcrResult:
    return OcrResult(
        engine="openai",
        columns=columns if columns is not None else [
            OcrColumn(col_idx=0, is_final=False),
            OcrColumn(col_idx=1, is_final=True),
        ],
        students=students if students is not None else [
            OcrStudent(row_idx=0, number=1, full_name_raw="Иванов Иван Иванович"),
            OcrStudent(row_idx=1, number=2, full_name_raw="Петров Пётр Петрович"),
        ],
        cells=cells if cells is not None else [
            OcrCell(row_idx=0, col_idx=0, raw_text="4+", confidence=0.9, bbox=(10, 10, 20, 20)),
            OcrCell(row_idx=0, col_idx=1, raw_text="5", confidence=0.85),
            OcrCell(row_idx=1, col_idx=0, raw_text="нб", confidence=0.7),
        ],
    )


class _FakeAdapter:
    """Адаптер-заглушка для тестов ансамбля: возвращает заранее заданный результат или ошибку."""

    name = "openai"

    def __init__(self, model: str, payload: OcrResult | Exception):
        self.model = model
        self._payload = payload

    def recognize(self, image_path, *, layout=None) -> OcrResult:
        if isinstance(self._payload, Exception):
            raise self._payload
        return copy.deepcopy(self._payload)


# --------------------------------------------------------------------------- #
# OpenAiCompatOcr: запрос, фото как есть, единый формат
# --------------------------------------------------------------------------- #

def test_openai_adapter_sends_original_photo_and_unified_prompt(tmp_path):
    photo = _journal_image_path(tmp_path)
    captured: dict = {}
    adapter = OpenAiCompatOcr(
        base_url="https://api.test/v1", api_key="sk-test", model="gpt-4o-mini",
        preprocess="none", transport=_chat_transport(FULL_RESPONSE, captured),
    )
    res = adapter.recognize(photo)

    assert captured["url"] == "https://api.test/v1/chat/completions"
    assert captured["headers"]["authorization"] == "Bearer sk-test"
    body = captured["body"]
    assert body["model"] == "gpt-4o-mini"
    assert body["temperature"] == 0
    assert body["response_format"] == {"type": "json_object"}
    text = next(p for p in body["messages"][0]["content"] if p["type"] == "text")["text"]
    assert text == VLM_PROMPT
    for key in ('"columns"', '"students"', '"cells"'):
        assert key in text

    # Уходит исходное фото: колонка ФИО не закрашена, имена видны (тёмные пиксели).
    sent = _decode_image_from_request(body)
    h, w = sent.shape[:2]
    assert (w, h) == (1200, 900)
    names_band = sent[int(h * 0.25) : int(h * 0.75), int(w * 0.18) : int(w * 0.39)]
    assert int((names_band < 120).sum()) > 500

    # ФИО читаются моделью и сохраняются.
    assert res.engine == "openai"
    assert [s.full_name_raw for s in res.students] == [
        "Багомедов Виталий Витальевич", "Дагатова Марьям Магомедовна",
    ]
    assert [c.raw_text for c in res.cells] == ["4+", "5", "нб"]
    assert res.raw["model"] == "gpt-4o-mini"
    assert res.raw["preprocess"]["mode"] == "none"


def test_openai_adapter_enhance_preprocessing_changes_image(tmp_path):
    photo = _journal_image_path(tmp_path)
    captured_none: dict = {}
    captured_enh: dict = {}
    OpenAiCompatOcr(
        base_url="https://api.test/v1", model="m", preprocess="none",
        transport=_chat_transport(FULL_RESPONSE, captured_none),
    ).recognize(photo)
    res = OpenAiCompatOcr(
        base_url="https://api.test/v1", model="m", preprocess="enhance",
        transport=_chat_transport(FULL_RESPONSE, captured_enh),
    ).recognize(photo)

    img_none = _decode_image_from_request(captured_none["body"])
    img_enh = _decode_image_from_request(captured_enh["body"])
    assert img_none.shape == img_enh.shape
    assert res.raw["preprocess"]["mode"] == "enhance"
    # CLAHE + резкость меняют картинку (не пустая операция).
    assert float(np.abs(img_none.astype(int) - img_enh.astype(int)).mean()) > 0.5


def test_openai_adapter_falls_back_without_json_mode(tmp_path):
    photo = _journal_image_path(tmp_path)
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        calls.append(body)
        if "response_format" in body or body["messages"][0]["content"][1]["image_url"].get("detail"):
            return httpx.Response(400, json={"error": {"message": "unsupported response_format"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(FULL_RESPONSE)}}]})

    adapter = OpenAiCompatOcr(
        base_url="https://api.test/v1", model="m", detail="high",
        transport=httpx.MockTransport(handler),
    )
    res = adapter.recognize(photo)
    assert len(calls) == 2
    assert "response_format" not in calls[1]
    assert "detail" not in calls[1]["messages"][0]["content"][1]["image_url"]
    assert len(res.students) == 2


def test_openai_adapter_http_error_message(tmp_path):
    photo = _journal_image_path(tmp_path)
    captured: dict = {}
    adapter = OpenAiCompatOcr(
        base_url="https://api.test/v1", api_key="bad", model="m",
        transport=_chat_transport({}, captured, status=401),
    )
    with pytest.raises(OcrError) as exc:
        adapter.recognize(photo)
    assert "401" in str(exc.value)


def test_openai_adapter_retries_on_invalid_json(tmp_path):
    photo = _journal_image_path(tmp_path)
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        content = "не json" if calls["n"] == 1 else json.dumps(FULL_RESPONSE)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    res = OpenAiCompatOcr(
        base_url="https://api.test/v1", model="m", transport=httpx.MockTransport(handler)
    ).recognize(photo)
    assert calls["n"] == 2
    assert len(res.cells) == 3


def test_openai_adapter_retries_on_schema_violation(tmp_path):
    photo = _journal_image_path(tmp_path)
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        prompt = body["messages"][0]["content"][0]["text"]
        calls.append(prompt)
        if len(calls) == 1:
            # Нет обязательного ключа columns — ответ не по единой схеме.
            content = json.dumps({"students": [], "cells": []})
        else:
            content = json.dumps(FULL_RESPONSE)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    res = OpenAiCompatOcr(
        base_url="https://api.test/v1", model="m", transport=httpx.MockTransport(handler)
    ).recognize(photo)
    assert len(calls) == 2
    assert "columns" in calls[1] and "схем" in calls[1]
    assert len(res.students) == 2


def test_openai_adapter_raises_after_two_schema_failures(tmp_path):
    photo = _journal_image_path(tmp_path)
    captured: dict = {}
    adapter = OpenAiCompatOcr(
        base_url="https://api.test/v1", model="m",
        transport=_chat_transport({"students": [], "cells": []}, captured),
    )
    with pytest.raises(OcrError) as exc:
        adapter.recognize(photo)
    assert "схем" in str(exc.value)


def test_openai_adapter_sends_reasoning_effort(tmp_path):
    photo = _journal_image_path(tmp_path)
    captured: dict = {}
    adapter = OpenAiCompatOcr(
        base_url="https://api.test/v1", model="m", reasoning_effort="none",
        transport=_chat_transport(FULL_RESPONSE, captured),
    )
    adapter.recognize(photo)
    assert captured["body"]["reasoning_effort"] == "none"


def test_openai_adapter_omits_reasoning_effort_by_default(tmp_path):
    photo = _journal_image_path(tmp_path)
    captured: dict = {}
    OpenAiCompatOcr(
        base_url="https://api.test/v1", model="m",
        transport=_chat_transport(FULL_RESPONSE, captured),
    ).recognize(photo)
    assert "reasoning_effort" not in captured["body"]


def test_openai_adapter_falls_back_without_reasoning_effort(tmp_path):
    photo = _journal_image_path(tmp_path)
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        calls.append(body)
        if "reasoning_effort" in body:
            return httpx.Response(400, json={"error": {"message": "unsupported reasoning_effort"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(FULL_RESPONSE)}}]})

    res = OpenAiCompatOcr(
        base_url="https://api.test/v1", model="m", reasoning_effort="none",
        transport=httpx.MockTransport(handler),
    ).recognize(photo)
    assert len(calls) == 2
    assert "reasoning_effort" not in calls[1]
    assert len(res.students) == 2


def test_openai_adapter_truncated_response_is_not_retried(tmp_path):
    """finish_reason=length: ответ обрезан лимитом токенов — повтор с тем же промптом бессмыслен."""
    photo = _journal_image_path(tmp_path)
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, json={
            "choices": [{
                "message": {"content": '{"columns": [], "students": [], "cells": [{"row_idx": 0,'},
                "finish_reason": "length",
            }]
        })

    adapter = OpenAiCompatOcr(
        base_url="https://api.test/v1", model="m", transport=httpx.MockTransport(handler)
    )
    with pytest.raises(OcrError) as exc:
        adapter.recognize(photo)
    assert calls["n"] == 1
    assert "finish_reason=length" in str(exc.value)
    assert "OPENAI_REASONING_EFFORT" in str(exc.value)


def test_parse_vlm_json_strict_requires_sections():
    with pytest.raises(ValueError):
        parse_vlm_json({"students": [], "cells": []}, strict=True)
    with pytest.raises(ValueError):
        parse_vlm_json({"columns": [], "students": [], "cells": [{"row_idx": 0, "col_idx": 0}]}, strict=True)
    # Без strict старые вольности допустимы.
    res = parse_vlm_json({"students": [{"row_idx": 0, "full_name_raw": "А"}], "cells": []})
    assert len(res.students) == 1


def test_canonicalize_result_sorts_dedupes_and_fills_refs():
    res = OcrResult(
        engine="openai",
        columns=[
            OcrColumn(col_idx=2, is_final=False),
            OcrColumn(col_idx=0, is_final=True),
            OcrColumn(col_idx=0, is_final=False),
        ],
        students=[OcrStudent(row_idx=1, number=2, full_name_raw="Б"), OcrStudent(row_idx=0, number=1, full_name_raw="А")],
        cells=[
            OcrCell(row_idx=1, col_idx=2, raw_text="  4   нб ", confidence=0.5),
            OcrCell(row_idx=1, col_idx=2, raw_text="4", confidence=0.9),
            OcrCell(row_idx=0, col_idx=5, raw_text="5", confidence=0.8, is_final=False),
            OcrCell(row_idx=7, col_idx=0, raw_text="3", confidence=0.7),
        ],
    )
    out = canonicalize_result(res)
    assert [c.col_idx for c in out.columns] == [0, 2, 5]
    assert out.columns[0].is_final is True  # первая колонка с col_idx=0
    assert [s.row_idx for s in out.students] == [0, 1, 7]  # строка 7 добавлена по ячейке
    assert out.students[2].full_name_raw == ""
    by_key = {(c.row_idx, c.col_idx): c for c in out.cells}
    assert len(out.cells) == 3
    assert by_key[(1, 2)].raw_text == "4" and by_key[(1, 2)].confidence == 0.9
    assert by_key[(0, 5)].raw_text == "5"
    assert by_key[(7, 0)].raw_text == "3"


# --------------------------------------------------------------------------- #
# Фабрика: одна модель и две модели (ансамбль)
# --------------------------------------------------------------------------- #

def _settings(tmp_path, **overrides) -> Settings:
    base = dict(
        ocr_backend="openai",
        openai_base_url="https://api.test/v1",
        openai_api_key="sk-test",
        openai_model="gpt-4o-mini",
        openai_model_2="",
        upload_dir=tmp_path / "uploads",
        cell_dir=tmp_path / "cells",
        database_url=f"sqlite:///{(tmp_path / 't.sqlite3').as_posix()}",
    )
    base.update(overrides)
    return Settings(_env_file=None, **base)


def test_factory_single_model_returns_openai_adapter(tmp_path):
    adapter = get_ocr_adapter(settings=_settings(tmp_path))
    assert isinstance(adapter, OpenAiCompatOcr)
    assert adapter.model == "gpt-4o-mini"
    assert adapter.preprocess == "enhance"
    assert adapter.max_side == 1600


def test_factory_two_models_returns_ensemble(tmp_path):
    adapter = get_ocr_adapter(
        settings=_settings(tmp_path, openai_model_2="gpt-4o", openai_preprocess="none", openai_max_side=1280)
    )
    assert isinstance(adapter, EnsembleOcr)
    assert [a.model for a in adapter.adapters] == ["gpt-4o-mini", "gpt-4o"]
    assert adapter.models == ["gpt-4o-mini", "gpt-4o"]
    assert all(a.preprocess == "none" and a.max_side == 1280 for a in adapter.adapters)


def test_factory_same_model_twice_is_not_ensemble(tmp_path):
    adapter = get_ocr_adapter(settings=_settings(tmp_path, openai_model_2="gpt-4o-mini"))
    assert isinstance(adapter, OpenAiCompatOcr)


@pytest.mark.parametrize("alias", ["openai", "openai_compatible", "openai-compatible", "compatible"])
def test_factory_openai_aliases(tmp_path, alias):
    adapter = get_ocr_adapter(settings=_settings(tmp_path, ocr_backend=alias))
    assert isinstance(adapter, OpenAiCompatOcr)


def test_factory_unknown_backend_raises(tmp_path):
    with pytest.raises(ValueError):
        get_ocr_adapter(settings=_settings(tmp_path, ocr_backend="magic"))


# --------------------------------------------------------------------------- #
# Два провайдера: отдельные base URL / ключ / модель
# --------------------------------------------------------------------------- #

def test_factory_two_different_providers_uses_separate_endpoints(tmp_path):
    adapter = get_ocr_adapter(
        settings=_settings(
            tmp_path,
            openai_2_base_url="https://other.test/v1",
            openai_2_api_key="sk-other",
            openai_2_model="qwen-vl-max",
        )
    )
    assert isinstance(adapter, EnsembleOcr)
    first, second = adapter.adapters
    assert first.base_url == "https://api.test/v1"
    assert first.api_key == "sk-test"
    assert first.model == "gpt-4o-mini"
    assert first.label == "gpt-4o-mini"
    assert second.base_url == "https://other.test/v1"
    assert second.api_key == "sk-other"
    assert second.model == "qwen-vl-max"
    assert second.label == "qwen-vl-max"
    assert adapter.models == ["gpt-4o-mini", "qwen-vl-max"]


def test_factory_second_provider_without_key_does_not_inherit_primary_key(tmp_path):
    adapter = get_ocr_adapter(
        settings=_settings(
            tmp_path,
            openai_2_base_url="https://local.test/v1",
            openai_2_api_key="",
            openai_2_model="qwen-vl-max",
        )
    )
    assert isinstance(adapter, EnsembleOcr)
    assert adapter.adapters[1].base_url == "https://local.test/v1"
    assert adapter.adapters[1].api_key == ""


def test_factory_second_model_same_provider_inherits_and_overrides(tmp_path):
    adapter = get_ocr_adapter(
        settings=_settings(
            tmp_path,
            openai_2_model="gpt-4o",
            openai_2_preprocess="none",
            openai_2_json_mode="false",
            openai_2_max_side="1280",
            openai_2_vision_detail="none",
        )
    )
    assert isinstance(adapter, EnsembleOcr)
    first, second = adapter.adapters
    assert second.base_url == first.base_url == "https://api.test/v1"
    assert second.api_key == "sk-test"  # ключ наследуется у того же провайдера
    assert second.model == "gpt-4o"
    assert second.preprocess == "none"
    assert second.json_mode is False
    assert second.max_side == 1280
    assert second.detail == ""
    assert first.preprocess == "enhance" and first.json_mode is True
    assert first.max_side == 1600 and first.detail == "high"


def test_factory_reasoning_effort_inherits_and_overrides(tmp_path):
    adapter = get_ocr_adapter(
        settings=_settings(
            tmp_path,
            openai_model_2="gpt-4o",
            openai_reasoning_effort="none",
            openai_2_reasoning_effort="low",
        )
    )
    assert isinstance(adapter, EnsembleOcr)
    first, second = adapter.adapters
    assert first.reasoning_effort == "none"
    assert second.reasoning_effort == "low"


def test_factory_second_reasoning_effort_off_disables_parameter(tmp_path):
    adapter = get_ocr_adapter(
        settings=_settings(
            tmp_path,
            openai_model_2="gpt-4o",
            openai_reasoning_effort="none",
            openai_2_reasoning_effort="off",
        )
    )
    assert isinstance(adapter, EnsembleOcr)
    assert adapter.adapters[0].reasoning_effort == "none"
    assert adapter.adapters[1].reasoning_effort == ""


def test_factory_same_model_on_two_providers_gets_host_labels(tmp_path):
    adapter = get_ocr_adapter(
        settings=_settings(
            tmp_path,
            openai_2_base_url="https://other.test/v1",
            openai_2_api_key="sk-other",
            openai_2_model="gpt-4o-mini",
        )
    )
    assert isinstance(adapter, EnsembleOcr)
    assert [a.label for a in adapter.adapters] == [
        "gpt-4o-mini · api.test",
        "gpt-4o-mini · other.test",
    ]
    assert adapter.models == ["gpt-4o-mini · api.test", "gpt-4o-mini · other.test"]


def test_factory_duplicate_provider_model_is_ignored(tmp_path):
    adapter = get_ocr_adapter(
        settings=_settings(
            tmp_path,
            openai_2_base_url="https://api.test/v1/",
            openai_2_model="gpt-4o-mini",
        )
    )
    assert isinstance(adapter, OpenAiCompatOcr)


def test_factory_legacy_openai_model_2_still_works(tmp_path):
    adapter = get_ocr_adapter(settings=_settings(tmp_path, openai_model_2="gpt-4o"))
    assert isinstance(adapter, EnsembleOcr)
    assert [a.model for a in adapter.adapters] == ["gpt-4o-mini", "gpt-4o"]
    assert adapter.adapters[1].base_url == "https://api.test/v1"
    assert adapter.adapters[1].api_key == "sk-test"


def test_factory_openai_2_model_takes_precedence_over_legacy(tmp_path):
    adapter = get_ocr_adapter(
        settings=_settings(tmp_path, openai_model_2="legacy-model", openai_2_model="new-model")
    )
    assert isinstance(adapter, EnsembleOcr)
    assert [a.model for a in adapter.adapters] == ["gpt-4o-mini", "new-model"]


def test_providers_labels_and_groups(tmp_path):
    settings = _settings(
        tmp_path,
        openai_2_model="gpt-4o",
        openai_2_base_url="",
        openai_2_api_key="",
    )
    providers = openai_providers(settings)
    assert [p.name for p in providers] == ["openai", "openai_2"]
    assert provider_labels(providers) == ["gpt-4o-mini", "gpt-4o"]
    groups = group_providers(providers)
    assert len(groups) == 1
    assert groups[0].base_url == "https://api.test/v1"
    assert groups[0].models == ["gpt-4o-mini", "gpt-4o"]
    assert groups[0].host == "api.test"

    other = ProviderConfig(
        name="openai_2", base_url="https://other.test/v1", api_key="sk-other", model="gpt-4o-mini"
    )
    primary = providers[0]
    assert provider_labels([primary, other]) == [
        "gpt-4o-mini · api.test",
        "gpt-4o-mini · other.test",
    ]
    groups = group_providers([primary, other])
    assert len(groups) == 2
    assert [g.host for g in groups] == ["api.test", "other.test"]
    assert [g.models for g in groups] == [["gpt-4o-mini"], ["gpt-4o-mini"]]


# --------------------------------------------------------------------------- #
# Ансамбль: сравнение ответов двух моделей
# --------------------------------------------------------------------------- #

def test_merge_agrees_ignores_modifier_differences():
    a = _result()
    b = _result(cells=[
        OcrCell(row_idx=0, col_idx=0, raw_text="4", confidence=0.8),   # «4+» vs «4» — та же оценка
        OcrCell(row_idx=0, col_idx=1, raw_text="5", confidence=0.9),
        OcrCell(row_idx=1, col_idx=0, raw_text="нб", confidence=0.6),
    ])
    merged, meta = merge_results([("model-a", a), ("model-b", b)])
    assert meta["conflicts"] == []
    assert meta["column_conflicts"] == []
    assert meta["strategy"] == "number"
    assert all(not c.conflict and c.candidates is None for c in merged.cells)
    by_key = {(c.row_idx, c.col_idx): c for c in merged.cells}
    # Основной вариант берётся у ведущей модели (первой), а не по уверенности.
    assert by_key[(0, 0)].raw_text == "4+" and by_key[(0, 0)].confidence == 0.9
    assert by_key[(1, 0)].raw_text == "нб"


def test_merge_primary_model_wins_regardless_of_confidence():
    a = _result(cells=[
        OcrCell(row_idx=0, col_idx=0, raw_text="4", confidence=0.5),
        OcrCell(row_idx=0, col_idx=1, raw_text="5", confidence=0.5),
    ])
    b = _result(cells=[
        OcrCell(row_idx=0, col_idx=0, raw_text="3", confidence=0.99),
        OcrCell(row_idx=0, col_idx=1, raw_text="5", confidence=0.99),
    ])
    merged, _ = merge_results([("model-a", a), ("model-b", b)])
    by_key = {(c.row_idx, c.col_idx): c for c in merged.cells}
    # Даже при меньшей уверенности ведущая модель заполняет таблицу.
    assert by_key[(0, 0)].raw_text == "4" and by_key[(0, 0)].confidence == 0.5
    assert by_key[(0, 0)].conflict is True
    # Совпавшие ячейки тоже от ведущей модели.
    assert by_key[(0, 1)].raw_text == "5" and by_key[(0, 1)].confidence == 0.5


def test_merge_disagreement_marks_conflict_with_candidates():
    a = _result()
    b = _result(cells=[
        OcrCell(row_idx=0, col_idx=0, raw_text="3", confidence=0.8),
        OcrCell(row_idx=0, col_idx=1, raw_text="5", confidence=0.9),
        # ячейку (1, 0) «нб» вторая модель не вернула — это тоже расхождение
    ])
    merged, meta = merge_results([("model-a", a), ("model-b", b)])
    assert len(meta["conflicts"]) == 2
    by_key = {(c.row_idx, c.col_idx): c for c in merged.cells}
    c00 = by_key[(0, 0)]
    assert c00.conflict is True
    assert {c["model"] for c in c00.candidates} == {"model-a", "model-b"}
    assert c00.raw_text == "4+"  # уверенность 0.9 > 0.8
    cand_b = next(c for c in c00.candidates if c["model"] == "model-b")
    assert cand_b["raw_text"] == "3" and cand_b["values"] == [3]
    c10 = by_key[(1, 0)]
    assert c10.conflict is True
    cands = {c["model"]: c for c in c10.candidates}
    assert cands["model-a"]["raw_text"] == "нб" and cands["model-a"]["values"] == []
    assert cands["model-b"]["raw_text"] == "" and cands["model-b"]["values"] == []
    assert by_key[(0, 1)].conflict is False


def test_merge_matches_rows_by_number_when_order_differs():
    a = _result()
    b = _result(
        students=[
            OcrStudent(row_idx=0, number=2, full_name_raw="Петров Пётр Петрович"),
            OcrStudent(row_idx=1, number=1, full_name_raw="Иванов Иван Иванович"),
        ],
        cells=[
            OcrCell(row_idx=0, col_idx=0, raw_text="нб", confidence=0.9),
            OcrCell(row_idx=1, col_idx=0, raw_text="4+", confidence=0.9),
            OcrCell(row_idx=1, col_idx=1, raw_text="5", confidence=0.9),
        ],
    )
    merged, meta = merge_results([("model-a", a), ("model-b", b)])
    assert meta["strategy"] == "number"
    assert meta["conflicts"] == []
    by_number = {s.number: s for s in merged.students}
    assert by_number[1].full_name_raw == "Иванов Иван Иванович"
    by_key = {(c.row_idx, c.col_idx): c for c in merged.cells}
    row1 = by_number[1].row_idx
    row2 = by_number[2].row_idx
    assert by_key[(row1, 0)].raw_text == "4+"
    assert by_key[(row2, 0)].raw_text == "нб"


def test_merge_column_final_conflict_reported():
    a = _result()
    b = _result(columns=[OcrColumn(col_idx=0, is_final=False), OcrColumn(col_idx=1, is_final=False)])
    merged, meta = merge_results([("model-a", a), ("model-b", b)])
    assert len(meta["column_conflicts"]) == 1
    cc = meta["column_conflicts"][0]
    assert cc["col_idx"] == 1
    assert cc["flags"] == {"model-a": True, "model-b": False}
    # Тип колонки берётся из первой модели.
    assert next(c for c in merged.columns if c.col_idx == 1).is_final is True


def test_ensemble_one_model_fails_uses_other():
    ensemble = EnsembleOcr([
        _FakeAdapter("model-a", _result()),
        _FakeAdapter("model-b", OcrError("timeout")),
    ])
    res = ensemble.recognize("photo.jpg")
    assert len(res.students) == 2 and len(res.cells) == 3
    assert all(not c.conflict for c in res.cells)
    ens = res.raw["ensemble"]
    assert ens["used"] == ["model-a"]
    assert ens["failed"] and ens["failed"][0]["model"] == "model-b"
    assert "timeout" in ens["failed"][0]["error"]


def test_ensemble_all_models_fail_raises():
    ensemble = EnsembleOcr([
        _FakeAdapter("model-a", OcrError("401")),
        _FakeAdapter("model-b", OcrError("timeout")),
    ])
    with pytest.raises(OcrError) as exc:
        ensemble.recognize("photo.jpg")
    assert "model-a" in str(exc.value) and "model-b" in str(exc.value)


def test_ensemble_two_models_conflict_in_raw():
    ensemble = EnsembleOcr([
        _FakeAdapter("model-a", _result()),
        _FakeAdapter("model-b", _result(cells=[
            OcrCell(row_idx=0, col_idx=0, raw_text="3", confidence=0.8),
            OcrCell(row_idx=0, col_idx=1, raw_text="5", confidence=0.9),
            OcrCell(row_idx=1, col_idx=0, raw_text="нб", confidence=0.9),
        ])),
    ])
    res = ensemble.recognize("photo.jpg")
    assert res.engine == "ensemble"
    ens = res.raw["ensemble"]
    assert ens["models"] == ["model-a", "model-b"]
    assert ens["used"] == ["model-a", "model-b"]
    assert len(ens["conflicts"]) == 1
    assert ens["conflicts"][0]["row_idx"] == 0 and ens["conflicts"][0]["col_idx"] == 0
    assert set(res.raw["models"].keys()) == {"model-a", "model-b"}


# --------------------------------------------------------------------------- #
# API: конфликты моделей в таблице и их разрешение пользователем
# --------------------------------------------------------------------------- #

def _upload_journal(client, tmp_path: Path, group: str = "311 нед") -> int:
    photo = _journal_image_path(tmp_path)
    r = client.post(
        "/api/journals",
        data={"group": group, "title": "Ансамбль"},
        files={"file": ("journal.jpg", photo.read_bytes(), "image/jpeg")},
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_api_ensemble_conflicts_highlight_and_resolution(client, tmp_path, monkeypatch):
    jid = _upload_journal(client, tmp_path)
    a = _result(cells=[
        OcrCell(row_idx=0, col_idx=0, raw_text="4+", confidence=0.9, bbox=(520, 224, 50, 48)),
        OcrCell(row_idx=0, col_idx=1, raw_text="5", confidence=0.85),
        OcrCell(row_idx=1, col_idx=0, raw_text="нб", confidence=0.7),
    ])
    b = _result(cells=[
        OcrCell(row_idx=0, col_idx=0, raw_text="3", confidence=0.8, bbox=(520, 224, 50, 48)),
        OcrCell(row_idx=0, col_idx=1, raw_text="5", confidence=0.9),
        OcrCell(row_idx=1, col_idx=0, raw_text="нб", confidence=0.6),
    ])
    ensemble = EnsembleOcr([_FakeAdapter("model-a", a), _FakeAdapter("model-b", b)])
    monkeypatch.setattr("app.pipeline.get_ocr_adapter", lambda *args, **kwargs: ensemble)

    r = client.post(f"/api/journals/{jid}/recognize?sync=true")
    assert r.status_code == 200, r.text
    stats = r.json()["stats"]
    assert stats["conflicts"] == 1
    assert any("предложила" in w for w in stats["warnings"])

    grid = client.get(f"/api/journals/{jid}/grid").json()
    assert grid["conflict_count"] == 1
    assert any("предложила" in w for w in grid["warnings"])
    st = next(s for s in grid["students"] if s["number"] == 1)
    conflicts = [c for c in st["cells"] if c["conflict"]]
    assert len(conflicts) == 1
    cell = conflicts[0]
    assert cell["col_idx"] == 0
    assert cell["needs_review"] is True
    assert cell["values"] == [4]  # вариант ведущей модели (первой), не по уверенности
    cands = {c["model"]: c for c in cell["candidates"]}
    assert cands["model-a"]["raw_text"] == "4+" and cands["model-b"]["raw_text"] == "3"
    assert cands["model-a"]["primary"] is True and cands["model-b"]["primary"] is False
    # У соседних ячеек конфликтов нет.
    other = next(c for c in st["cells"] if c["col_idx"] == 1)
    assert other["conflict"] is False and other["candidates"] == []

    # Пользователь принимает вариант проверочной модели.
    r = client.patch(
        f"/api/cells/{cell['id']}",
        json={"raw_text": cands["model-b"]["raw_text"], "reviewed_by": "ui", "action": "confirm"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["values"] == [3]
    assert r.json()["needs_review"] is False

    grid = client.get(f"/api/journals/{jid}/grid").json()
    assert grid["conflict_count"] == 0
    st = next(s for s in grid["students"] if s["number"] == 1)
    resolved = next(c for c in st["cells"] if c["col_idx"] == 0)
    assert resolved["conflict"] is False
    assert resolved["candidates"] == []
    assert resolved["values"] == [3]
    assert resolved["reviewed_by"] == "ui"


def test_api_ensemble_dismiss_keeps_primary(client, tmp_path, monkeypatch):
    jid = _upload_journal(client, tmp_path)
    a = _result(cells=[
        OcrCell(row_idx=0, col_idx=0, raw_text="4+", confidence=0.9, bbox=(520, 224, 50, 48)),
        OcrCell(row_idx=0, col_idx=1, raw_text="5", confidence=0.85),
        OcrCell(row_idx=1, col_idx=0, raw_text="нб", confidence=0.7),
    ])
    b = _result(cells=[
        OcrCell(row_idx=0, col_idx=0, raw_text="3", confidence=0.8, bbox=(520, 224, 50, 48)),
        OcrCell(row_idx=0, col_idx=1, raw_text="5", confidence=0.9),
        OcrCell(row_idx=1, col_idx=0, raw_text="нб", confidence=0.6),
    ])
    ensemble = EnsembleOcr([_FakeAdapter("model-a", a), _FakeAdapter("model-b", b)])
    monkeypatch.setattr("app.pipeline.get_ocr_adapter", lambda *args, **kwargs: ensemble)
    r = client.post(f"/api/journals/{jid}/recognize?sync=true")
    assert r.status_code == 200, r.text
    grid = client.get(f"/api/journals/{jid}/grid").json()
    st = next(s for s in grid["students"] if s["number"] == 1)
    cell = next(c for c in st["cells"] if c["conflict"])
    assert cell["values"] == [4]

    # «Отклонить»: оценка ведущей модели остаётся, предложение скрывается.
    r = client.patch(f"/api/cells/{cell['id']}", json={"reviewed_by": "ui", "action": "dismiss"})
    assert r.status_code == 200, r.text
    assert r.json()["values"] == [4]
    assert r.json()["needs_review"] is False

    grid = client.get(f"/api/journals/{jid}/grid").json()
    assert grid["conflict_count"] == 0
    st = next(s for s in grid["students"] if s["number"] == 1)
    resolved = next(c for c in st["cells"] if c["col_idx"] == 0)
    assert resolved["values"] == [4]
    assert resolved["conflict"] is False and resolved["candidates"] == []
    assert resolved["reviewed_by"] == "ui"


def test_api_ensemble_failed_model_warns(client, tmp_path, monkeypatch):
    jid = _upload_journal(client, tmp_path)
    ensemble = EnsembleOcr([
        _FakeAdapter("model-a", _result()),
        _FakeAdapter("model-b", OcrError("timeout")),
    ])
    monkeypatch.setattr("app.pipeline.get_ocr_adapter", lambda *args, **kwargs: ensemble)
    r = client.post(f"/api/journals/{jid}/recognize?sync=true")
    assert r.status_code == 200, r.text
    stats = r.json()["stats"]
    assert stats["conflicts"] == 0
    assert any("model-b не ответила" in w and "timeout" in w for w in stats["warnings"])
    grid = client.get(f"/api/journals/{jid}/grid").json()
    assert grid["conflict_count"] == 0
    assert any("model-b не ответила" in w for w in grid["warnings"])
    # Данные от оставшейся модели на месте.
    st = next(s for s in grid["students"] if s["number"] == 1)
    assert next(c for c in st["cells"] if c["col_idx"] == 0)["values"] == [4]


def test_api_ensemble_column_type_conflict_no_warning(client, tmp_path, monkeypatch):
    jid = _upload_journal(client, tmp_path)
    a = _result()
    b = _result(columns=[OcrColumn(col_idx=0, is_final=False), OcrColumn(col_idx=1, is_final=False)])
    ensemble = EnsembleOcr([_FakeAdapter("model-a", a), _FakeAdapter("model-b", b)])
    monkeypatch.setattr("app.pipeline.get_ocr_adapter", lambda *args, **kwargs: ensemble)
    r = client.post(f"/api/journals/{jid}/recognize?sync=true")
    assert r.status_code == 200, r.text
    warnings = r.json()["stats"]["warnings"]
    assert not any("типе колонки" in w for w in warnings)
