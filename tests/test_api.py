"""Тесты HTTP API (FastAPI TestClient)."""
from __future__ import annotations

import json

from app.config import get_settings
from app.ocr.base import OcrCell, OcrColumn, OcrResult, OcrStudent
from app.ocr.stub import sidecar_path

def _synthetic_photo() -> bytes:
    """Валидный JPEG для тестов загрузки (без зависимости от каталога photos/)."""
    import cv2
    import numpy as np

    img = np.full((120, 80, 3), 255, dtype=np.uint8)
    cv2.putText(img, "5", (20, 80), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (20, 20, 20), 4)
    ok, encoded = cv2.imencode(".jpg", img)
    assert ok
    return encoded.tobytes()


def _demo(client) -> int:
    r = client.post("/api/journals/demo")
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_index_page(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "Students Journal OCR" in r.text
    assert "/static/app.js" in r.text


def test_health(client):
    assert client.get("/api/health").json() == {"status": "ok"}


def test_demo_journal_full_flow(client):
    jid = _demo(client)

    journals = client.get("/api/journals").json()
    assert any(j["id"] == jid and j["status"] == "recognized" for j in journals)

    grid = client.get(f"/api/journals/{jid}/grid").json()
    assert len(grid["students"]) == 12
    assert "columns" not in grid and "cells" not in grid
    assert grid["discrepancy_count"] == 0
    st = grid["students"][0]
    assert st["full_name"] == "Багомедов Виталий Витальевич"
    assert st["result"]["final_score"] == 2.7
    assert grid["journal"]["status"] == "recognized"
    # только счётчики: обычные 2–5 и «нб», отдельно — итоговые
    assert st["counts"] == {
        "reg2": 3, "reg3": 3, "reg4": 1, "reg5": 0, "reg_nb": 3,
        "fin2": 0, "fin3": 0, "fin4": 0, "fin5": 0,
    }
    assert st["second"] is None
    # у №10 один «нб»
    assert grid["students"][9]["counts"]["reg_nb"] == 1

    report = client.get(f"/api/journals/{jid}/report?format=json").json()
    assert len(report["rows"]) == 12
    assert "columns" not in report
    assert report["rows"][2]["final_score"] == 2.9
    row1 = report["rows"][0]
    assert row1["counts"]["reg2"] == 3 and row1["counts"]["reg_nb"] == 3
    assert row1["avg_regular"] == 2.71

    csv_resp = client.get(f"/api/journals/{jid}/report?format=csv")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    assert "attachment" in csv_resp.headers["content-disposition"]
    assert "Багомедов" in csv_resp.content.decode("utf-8-sig")

    xlsx_resp = client.get(f"/api/journals/{jid}/report?format=xlsx")
    assert xlsx_resp.status_code == 200
    assert xlsx_resp.content[:2] == b"PK"

    # У демо-эталона нет фото (photos/ не входит в репозиторий) — кнопка и эндпоинт фото недоступны.
    assert grid["journal"]["has_photo"] is False
    assert any(j["id"] == jid and j["has_photo"] is False for j in journals)
    assert client.get(f"/api/journals/{jid}/photo").status_code == 404

    sid = grid["students"][0]["id"]
    student_res = client.get(f"/api/students/{sid}/result").json()
    assert student_res["final_score"] == 2.7 and student_res["journal_id"] == jid


def test_patch_student_counts(client):
    jid = _demo(client)
    grid = client.get(f"/api/journals/{jid}/grid").json()
    st = grid["students"][0]
    sid = st["id"]
    assert st["result"]["final_score"] == 2.7

    new_counts = {
        "reg4": 3, "reg5": 1, "fin4": 1, "fin5": 1,
    }
    r = client.patch(f"/api/journals/{jid}/students/{sid}/counts", json=new_counts)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["journal_id"] == jid and body["student_id"] == sid
    assert body["counts"] == {
        "reg2": 0, "reg3": 0, "reg4": 3, "reg5": 1, "reg_nb": 0,
        "fin2": 0, "fin3": 0, "fin4": 1, "fin5": 1,
    }
    assert body["avg_regular"] == 4.25
    assert body["avg_final"] == 4.5
    assert body["final_score"] == 4.4  # (4.25 + 4.5) / 2 = 4.375 -> 4.4
    assert body["status"] == "ok"
    assert body["second"] is None

    grid2 = client.get(f"/api/journals/{jid}/grid").json()
    st2 = grid2["students"][0]
    assert st2["counts"]["reg4"] == 3 and st2["counts"]["fin5"] == 1
    assert st2["result"]["final_score"] == 4.4
    assert grid2["discrepancy_count"] == 0

    # ошибки валидации -> 422 (схема CountsPatch проверяет ge=0 и int)
    assert client.patch(f"/api/journals/{jid}/students/{sid}/counts", json={"reg2": -1}).status_code == 422
    assert client.patch(f"/api/journals/{jid}/students/{sid}/counts", json={"reg2": 1.5}).status_code == 422
    assert client.patch(f"/api/journals/{jid}/students/{sid}/counts", json={"reg2": "abc"}).status_code == 422
    # несуществующий студент/журнал -> 400 (ValueError сервиса)
    assert client.patch(f"/api/journals/{jid}/students/999999/counts", json={"reg2": 1}).status_code == 400
    assert client.patch("/api/journals/999999/students/1/counts", json={"reg2": 1}).status_code == 400

    # после ошибок счётчики не изменились
    st3 = client.get(f"/api/journals/{jid}/grid").json()["students"][0]
    assert st3["counts"] == st2["counts"]


def test_legacy_cell_column_endpoints_removed(client):
    jid = _demo(client)
    assert client.patch("/api/cells/1", json={"raw_text": "5"}).status_code == 404
    assert client.delete("/api/columns/1").status_code == 404
    assert client.post(f"/api/journals/{jid}/columns", json={"kind": "lesson"}).status_code == 404
    assert client.get("/api/cells/1/crop").status_code == 404


def test_delete_student_from_journal(client):
    jid = _demo(client)
    grid = client.get(f"/api/journals/{jid}/grid").json()
    assert len(grid["students"]) == 12
    victim = grid["students"][0]

    r = client.delete(f"/api/journals/{jid}/students/{victim['id']}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["student_id"] == victim["id"]
    assert body["results"] == 1
    assert body["cells"] == 0 and body["grades"] == 0
    assert body["student_deleted"] is True
    assert body["students"] == 11

    grid2 = client.get(f"/api/journals/{jid}/grid").json()
    assert len(grid2["students"]) == 11
    assert all(s["id"] != victim["id"] for s in grid2["students"])
    report = client.get(f"/api/journals/{jid}/report?format=json").json()
    assert len(report["rows"]) == 11
    assert all(row["student_id"] != victim["id"] for row in report["rows"])

    # повторное удаление — уже нет такого студента в журнале
    assert client.delete(f"/api/journals/{jid}/students/{victim['id']}").status_code == 404
    assert client.delete(f"/api/journals/{jid}/students/999999").status_code == 404
    assert client.delete(f"/api/journals/999999/students/{victim['id']}").status_code == 404


def test_recalc_endpoint(client):
    jid = _demo(client)
    r = client.post(f"/api/journals/{jid}/recalc")
    assert r.status_code == 200
    assert r.json() == {"journal_id": jid, "students": 12}


def test_compare_endpoint(client):
    ref_id = _demo(client)
    cand_id = _demo(client)
    r = client.post(f"/api/journals/{cand_id}/compare", json={"reference_id": ref_id})
    assert r.status_code == 200
    metrics = r.json()
    assert metrics["students_matched"] == 12
    assert metrics["grade_accuracy"] == 1.0
    assert metrics["final_accuracy"] == 1.0
    assert client.post(f"/api/journals/{cand_id}/compare", json={"reference_id": 99999}).status_code == 404


def test_delete_journal_with_content_and_photo(client):
    r = client.post(
        "/api/journals",
        data={"group": "Удаляемая", "title": "На удаление"},
        files={"file": ("photo.jpg", b"\xff\xd8\xff\xe0fake", "image/jpeg")},
    )
    assert r.status_code == 201, r.text
    jid = r.json()["id"]
    photo_path = next(get_settings().upload_path.glob(f"journal_{jid}.*"))
    assert photo_path.exists()

    res = client.delete(f"/api/journals/{jid}")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["journal_id"] == jid and body["title"] == "На удаление"
    assert not photo_path.exists()
    assert client.get(f"/api/journals/{jid}").status_code == 404
    assert client.get(f"/api/journals/{jid}/grid").status_code == 404
    assert all(j["id"] != jid for j in client.get("/api/journals").json())
    assert client.delete(f"/api/journals/{jid}").status_code == 404
    assert client.delete("/api/journals/999999").status_code == 404


def test_delete_demo_journal_removes_data(client):
    jid = _demo(client)
    grid = client.get(f"/api/journals/{jid}/grid").json()
    assert len(grid["students"]) == 12

    res = client.delete(f"/api/journals/{jid}")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["results"] == 12
    assert body["columns"] == 0 and body["cells"] == 0 and body["grades"] == 0
    assert body["students_deleted"] == 12
    assert client.get(f"/api/journals/{jid}/grid").status_code == 404
    assert client.get(f"/api/students/{grid['students'][0]['id']}/result").status_code == 404


def test_upload_validation(client):
    r = client.post("/api/journals", data={"group": "X", "title": "T"},
                    files={"file": ("notes.txt", b"hello", "text/plain")})
    assert r.status_code == 400
    r = client.post("/api/journals", data={"group": "X", "title": "T"},
                    files={"file": ("empty.jpg", b"", "image/jpeg")})
    assert r.status_code == 400


def test_upload_photo_and_recognize_with_stub(client, monkeypatch, tmp_path):
    """Полный путь: загрузка фото -> sidecar JSON -> stub OCR -> счётчики -> отчёт."""
    r = client.post(
        "/api/journals",
        data={"group": "311 нед", "title": "Фото 311 нед"},
        files={"file": ("photo.jpg", _synthetic_photo(), "image/jpeg")},
    )
    assert r.status_code == 201, r.text
    jid = r.json()["id"]
    assert r.json()["status"] == "uploaded"

    # stub-адаптер читает sidecar рядом с загруженным фото
    upload_dir = get_settings().upload_path
    photo_path = next(upload_dir.glob(f"journal_{jid}.*"))
    sidecar = sidecar_path(photo_path)
    sidecar.write_text(json.dumps({
        "columns": [
            {"col_idx": 0, "is_final": False},
            {"col_idx": 1, "is_final": True},
        ],
        "students": [
            {"row_idx": 0, "number": 1, "full_name_raw": "1. Багомедов Виталий Витальевич"},
        ],
        "cells": [
            {"row_idx": 0, "col_idx": 0, "raw_text": "4+", "confidence": 0.9, "bbox": [100, 100, 60, 40]},
            {"row_idx": 0, "col_idx": 1, "raw_text": "5", "confidence": 0.95},
            {"row_idx": 0, "col_idx": 2, "raw_text": "3", "confidence": 0.8},  # колонки нет — обычная
        ],
    }, ensure_ascii=False), encoding="utf-8")

    r = client.post(f"/api/journals/{jid}/recognize?sync=true")
    assert r.status_code == 200, r.text
    stats = r.json()["stats"]
    assert stats["students"] == 1 and stats["columns"] == 3
    assert stats["cells"] == 3 and stats["grades"] == 3

    grid = client.get(f"/api/journals/{jid}/grid").json()
    assert grid["journal"]["status"] == "recognized"
    st = grid["students"][0]
    assert st["counts"] == {
        "reg2": 0, "reg3": 1, "reg4": 1, "reg5": 0, "reg_nb": 0,
        "fin2": 0, "fin3": 0, "fin4": 0, "fin5": 1,
    }
    assert st["result"]["avg_regular"] == 3.5  # (4 + 3) / 2
    assert st["result"]["avg_final"] == 5.0
    assert st["result"]["final_score"] == 4.3  # (3.5 + 5.0) / 2 = 4.25 -> 4.3
    assert st["second"] is None and grid["discrepancy_count"] == 0


def test_recognize_without_ocr_data_gives_warning(client):
    r = client.post(
        "/api/journals",
        data={"group": "Без OCR", "title": "Пусто"},
        files={"file": ("photo.jpg", b"\xff\xd8\xff\xe0fakejpeg", "image/jpeg")},
    )
    jid = r.json()["id"]
    # stub без sidecar: OCR вернёт пустой результат; изображение битое — пайплайн не должен падать
    r = client.post(f"/api/journals/{jid}/recognize?sync=true")
    assert r.status_code == 200, r.text
    grid = client.get(f"/api/journals/{jid}/grid").json()
    assert grid["students"] == []
    assert any("не распознаны" in w for w in grid["warnings"])


def test_recognize_with_fake_adapter_and_layout(client, monkeypatch):
    """Адаптер, возвращающий структуру с bbox; проверяем, что итоговая колонка определяется по шапке."""
    class FakeAdapter:
        name = "fake"

        def recognize(self, image_path, *, layout=None):
            return OcrResult(
                engine=self.name,
                columns=[OcrColumn(col_idx=0, header_raw=""), OcrColumn(col_idx=1, header_raw="Итоговая")],
                students=[OcrStudent(row_idx=0, number=7, full_name_raw="7. Тестов Тест Тестович")],
                cells=[
                    OcrCell(row_idx=0, col_idx=0, raw_text="5", confidence=0.99),
                    OcrCell(row_idx=0, col_idx=1, raw_text="4", confidence=0.99),
                ],
            )

    monkeypatch.setattr("app.pipeline.get_ocr_adapter", lambda settings=None: FakeAdapter())
    r = client.post(
        "/api/journals",
        data={"group": "Группа-Т", "title": "Тест"},
        files={"file": ("photo.jpg", b"\xff\xd8\xff\xe0fake", "image/jpeg")},
    )
    jid = r.json()["id"]
    r = client.post(f"/api/journals/{jid}/recognize?sync=true")
    assert r.status_code == 200, r.text
    grid = client.get(f"/api/journals/{jid}/grid").json()
    st = grid["students"][0]
    assert st["number"] == 7
    assert st["counts"]["reg5"] == 1 and st["counts"]["fin4"] == 1
    assert st["result"]["final_score"] == 4.5


def test_recognition_progress_stages(client, monkeypatch):
    """Адаптер с progress-колбэком: этапы попадают в /progress и grid."""

    class ProgressAdapter:
        name = "fake"
        label = "FakeModel"

        def recognize(self, image_path, *, layout=None, progress=None):
            if progress is not None:
                progress("retry", "повтор запроса")
            return OcrResult(
                engine=self.name,
                columns=[OcrColumn(col_idx=0, header_raw="Итоговая")],
                students=[OcrStudent(row_idx=0, number=1, full_name_raw="1. Иванов Иван")],
                cells=[OcrCell(row_idx=0, col_idx=0, raw_text="5", confidence=0.99)],
            )

    monkeypatch.setattr("app.pipeline.get_ocr_adapter", lambda settings=None: ProgressAdapter())
    r = client.post(
        "/api/journals",
        data={"group": "Группа-П", "title": "Прогресс"},
        files={"file": ("photo.jpg", b"\xff\xd8\xff\xe0fake", "image/jpeg")},
    )
    jid = r.json()["id"]

    # До распознавания прогресса ещё нет.
    assert client.get(f"/api/journals/{jid}/progress").json()["progress"] is None

    r = client.post(f"/api/journals/{jid}/recognize?sync=true")
    assert r.status_code == 200, r.text

    p = client.get(f"/api/journals/{jid}/progress").json()["progress"]
    assert p is not None
    assert p["stage"] == "done"
    assert p["active"] is False
    assert p["elapsed_seconds"] >= 0

    grid = client.get(f"/api/journals/{jid}/grid").json()
    assert grid["journal"]["progress"]["stage"] == "done"


def test_progress_endpoint_unknown_journal(client):
    r = client.get("/api/journals/999999/progress")
    assert r.status_code == 404


def test_openapi_docs_available(client):
    assert client.get("/openapi.json").status_code == 200
    assert client.get("/docs").status_code == 200


def test_upload_size_limit(client, monkeypatch):
    monkeypatch.setenv("MAX_UPLOAD_BYTES", "1000")
    get_settings.cache_clear()
    r = client.post(
        "/api/journals",
        data={"group": "Большая", "title": "Лимит"},
        files={"file": ("big.jpg", b"\xff\xd8\xff" + b"x" * 5000, "image/jpeg")},
    )
    assert r.status_code == 413
    assert all(j["title"] != "Лимит" for j in client.get("/api/journals").json())


def test_from_reference_rejects_external_photo_path(client):
    payload = {
        "group": "Путь",
        "title": "Traversal",
        "photo": "../../etc/passwd",
        "columns": [{"header_raw": "Итоговая", "is_final": True}],
        "students": [{"number": 1, "full_name_raw": "1. Иванов Иван", "cells": ["5"]}],
    }
    r = client.post("/api/journals/from-reference", json=payload)
    assert r.status_code == 422
    assert all(j["title"] != "Traversal" for j in client.get("/api/journals").json())


def test_api_key_guards_mutating_requests(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "api_key", "secret-key")
    assert client.post("/api/journals/demo").status_code == 401
    assert client.post("/api/journals/demo", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/api/journals").status_code == 200
    ok = client.post("/api/journals/demo", headers={"X-API-Key": "secret-key"})
    assert ok.status_code == 201
    ok_bearer = client.post(
        "/api/journals/demo", headers={"Authorization": "Bearer secret-key"}
    )
    assert ok_bearer.status_code == 201
