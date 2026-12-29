"""Тесты HTTP API (FastAPI TestClient)."""
from __future__ import annotations

import json
from pathlib import Path

from app.config import get_settings
from app.ocr.base import OcrCell, OcrColumn, OcrResult, OcrStudent
from app.ocr.stub import sidecar_path

ROOT = Path(__file__).resolve().parent.parent
PHOTO = ROOT / "photos" / "PXL_20261226_042526368.jpg"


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
    assert len(grid["columns"]) == 12
    assert grid["students"][0]["full_name"] == "Багомедов Виталий Витальевич"
    assert grid["students"][0]["result"]["final_score"] == 2.7
    assert grid["journal"]["status"] == "recognized"
    # «нб» у студентов: 5 пропусков у первого, пересдачи с «нб (пересдачи ...)» не считаются
    assert grid["students"][0]["absence_count"] == 5
    assert grid["students"][0]["absence_cols"] == [4, 5, 8, 9, 12]
    assert grid["students"][4]["absence_count"] == 1
    assert grid["students"][0]["cells"][3]["is_absence"] is True
    assert grid["students"][0]["cells"][2]["is_absence"] is False

    report = client.get(f"/api/journals/{jid}/report?format=json").json()
    assert len(report["rows"]) == 12
    assert report["rows"][2]["final_score"] == 2.9

    csv_resp = client.get(f"/api/journals/{jid}/report?format=csv")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    assert "attachment" in csv_resp.headers["content-disposition"]
    assert "Багомедов" in csv_resp.content.decode("utf-8-sig")

    xlsx_resp = client.get(f"/api/journals/{jid}/report?format=xlsx")
    assert xlsx_resp.status_code == 200
    assert xlsx_resp.content[:2] == b"PK"

    photo = client.get(f"/api/journals/{jid}/photo")
    assert photo.status_code == 200
    assert photo.headers["content-type"] == "image/jpeg"
    assert len(photo.content) > 100_000

    sid = grid["students"][0]["id"]
    student_res = client.get(f"/api/students/{sid}/result").json()
    assert student_res["final_score"] == 2.7 and student_res["journal_id"] == jid


def test_patch_cell_recalculates(client):
    jid = _demo(client)
    grid = client.get(f"/api/journals/{jid}/grid").json()
    st = grid["students"][0]
    cell = st["cells"][0]
    assert cell["raw_text"] == "2"

    r = client.patch(f"/api/cells/{cell['id']}", json={"raw_text": "5"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["values"] == [5] and body["needs_review"] is False

    grid2 = client.get(f"/api/journals/{jid}/grid").json()
    st2 = grid2["students"][0]
    # было 19/7=2.71 -> стало 22/7=3.14
    assert st2["result"]["avg_regular"] == 3.14
    assert st2["result"]["final_score"] == 3.1

    # несколько оценок в одной ячейке
    r = client.patch(f"/api/cells/{cell['id']}", json={"raw_text": "4+ 4"})
    assert r.json()["values"] == [4, 4]

    # «нб» очищает оценки
    r = client.patch(f"/api/cells/{cell['id']}", json={"raw_text": "нб"})
    assert r.json()["values"] == []


def test_patch_cell_errors(client):
    jid = _demo(client)
    grid = client.get(f"/api/journals/{jid}/grid").json()
    cell = grid["students"][0]["cells"][7]  # итоговая колонка
    assert cell["is_final"] is True

    assert client.patch("/api/cells/999999", json={"raw_text": "4"}).status_code == 404
    assert client.patch(f"/api/cells/{cell['id']}", json={}).status_code == 400
    # для итоговой колонки оценка 1 недопустима
    r = client.patch(f"/api/cells/{cell['id']}", json={"values": [1]})
    assert r.status_code == 400
    # после ошибки оценки не изменились
    grid2 = client.get(f"/api/journals/{jid}/grid").json()
    assert grid2["students"][0]["cells"][7]["values"] == cell["values"]


def test_patch_column_final_toggles_and_recalculates(client):
    jid = _demo(client)
    grid = client.get(f"/api/journals/{jid}/grid").json()
    col0 = grid["columns"][0]
    assert col0["is_final"] is False
    assert grid["students"][0]["result"]["final_score"] == 2.7

    # занятие 1 (оценка 2 у первого студента) отмечаем итоговым
    r = client.patch(f"/api/columns/{col0['id']}", json={"is_final": True})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["is_final"] is True and body["kind"] == "final" and body["ignored_ones"] == 0

    grid2 = client.get(f"/api/journals/{jid}/grid").json()
    assert grid2["columns"][0]["is_final"] is True
    assert all(st["cells"][0]["is_final"] is True for st in grid2["students"])
    st = grid2["students"][0]
    # обычные: [2,4,3,3,3,2] = 17/6 = 2.83; итоговые: [2] = 2.0; итог (2.83+2.0)/2 = 2.415 -> 2.4
    assert st["result"]["avg_regular"] == 2.83
    assert st["result"]["avg_final"] == 2.0
    assert st["result"]["final_score"] == 2.4

    report = client.get(f"/api/journals/{jid}/report?format=json").json()
    row = next(x for x in report["rows"] if x["number"] == 1)
    assert row["final_grades"] == [2]
    assert row["regular_grades"] == [2, 2, 3, 3, 3, 4]

    # снимаем отметку — расчёт возвращается к исходному
    r = client.patch(f"/api/columns/{col0['id']}", json={"is_final": False})
    assert r.status_code == 200, r.text
    assert r.json()["is_final"] is False and r.json()["kind"] == "lesson"
    grid3 = client.get(f"/api/journals/{jid}/grid").json()
    assert grid3["students"][0]["result"]["final_score"] == 2.7
    assert all(st["cells"][0]["is_final"] is False for st in grid3["students"])
    assert client.patch("/api/columns/999999", json={"is_final": True}).status_code == 404


def test_patch_column_final_reports_ignored_ones(client):
    r = client.post("/api/journals/from-reference", json={
        "group": "Тест-1",
        "title": "Единицы",
        "columns": [{"header_raw": "Занятие 1"}, {"header_raw": "Занятие 2"}],
        "students": [{"number": 1, "full_name_raw": "1. Иванов Иван", "cells": ["1", "5"]}],
    })
    assert r.status_code == 201, r.text
    jid = r.json()["id"]
    grid = client.get(f"/api/journals/{jid}/grid").json()
    col0 = grid["columns"][0]

    res = client.patch(f"/api/columns/{col0['id']}", json={"is_final": True})
    assert res.status_code == 200, res.text
    assert res.json()["ignored_ones"] == 1
    # оценка «1» в итоговой колонке не учитывается
    st = client.get(f"/api/journals/{jid}/grid").json()["students"][0]
    assert st["result"]["avg_final"] is None and st["result"]["avg_regular"] == 5.0


def test_patch_column_kind_credit(client):
    r = client.post("/api/journals/from-reference", json={
        "group": "Тест-зачёт",
        "title": "Зачёт",
        "columns": [
            {"header_raw": "Занятие 1"},
            {"header_raw": "Итоговая 1"},
            {"header_raw": "Зачёт", "kind": "credit"},
        ],
        "students": [{"number": 1, "full_name_raw": "1. Иванов Иван", "cells": ["4", "5", "4"]}],
    })
    assert r.status_code == 201, r.text
    jid = r.json()["id"]

    grid = client.get(f"/api/journals/{jid}/grid").json()
    assert [c["kind"] for c in grid["columns"]] == ["lesson", "final", "credit"]
    st = grid["students"][0]
    assert st["cells"][2]["kind"] == "credit" and st["cells"][2]["is_final"] is False
    assert st["result"]["avg_regular"] == 4.0 and st["result"]["avg_final"] == 5.0
    assert st["result"]["avg_credit"] == 4.0 and st["result"]["n_credit"] == 1
    # база (4.0 + 5.0)/2 = 4.5; + средний зачёт 4.0 = 8.5
    assert st["result"]["final_score"] == 8.5
    assert st["result"]["status"] == "ok"

    report = client.get(f"/api/journals/{jid}/report?format=json").json()
    row = report["rows"][0]
    assert row["credit_grades"] == [4] and row["regular_grades"] == [4] and row["final_grades"] == [5]
    assert row["avg_credit"] == 4.0 and row["final_score"] == 8.5

    # занятие 1 переводим в зачёт: обычных не остаётся, зачёты [4, 4] -> 4.0
    col0 = grid["columns"][0]
    res = client.patch(f"/api/columns/{col0['id']}", json={"kind": "credit"})
    assert res.status_code == 200, res.text
    assert res.json()["kind"] == "credit" and res.json()["is_final"] is False
    st2 = client.get(f"/api/journals/{jid}/grid").json()["students"][0]
    assert st2["result"]["avg_regular"] is None
    assert st2["result"]["avg_final"] == 5.0
    assert st2["result"]["avg_credit"] == 4.0 and st2["result"]["n_credit"] == 2
    # база = avg_final 5.0; + 4.0 = 9.0
    assert st2["result"]["final_score"] == 9.0
    assert st2["result"]["status"] == "no_regular"

    # обратно в обычное занятие
    res = client.patch(f"/api/columns/{col0['id']}", json={"kind": "lesson"})
    assert res.status_code == 200 and res.json()["kind"] == "lesson"
    st3 = client.get(f"/api/journals/{jid}/grid").json()["students"][0]
    assert st3["result"]["final_score"] == 8.5 and st3["result"]["avg_credit"] == 4.0

    # ошибки
    assert client.patch(f"/api/columns/{col0['id']}", json={}).status_code == 400
    assert client.patch(f"/api/columns/{col0['id']}", json={"kind": "exam"}).status_code == 422


def test_delete_student_from_journal(client):
    jid = _demo(client)
    grid = client.get(f"/api/journals/{jid}/grid").json()
    assert len(grid["students"]) == 12
    victim = grid["students"][0]

    r = client.delete(f"/api/journals/{jid}/students/{victim['id']}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["student_id"] == victim["id"]
    assert body["cells"] == 12 and body["grades"] > 0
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


def test_add_and_delete_column(client):
    jid = _demo(client)
    grid = client.get(f"/api/journals/{jid}/grid").json()
    n_cols = len(grid["columns"])
    n_students = len(grid["students"])
    assert n_cols == 12 and n_students == 12

    # добавить колонку занятия
    r = client.post(f"/api/journals/{jid}/columns", json={"kind": "lesson"})
    assert r.status_code == 201, r.text
    col = r.json()
    assert col["kind"] == "lesson" and col["is_final"] is False
    assert col["col_idx"] == n_cols and col["journal_id"] == jid
    assert col["lesson_no"] == 10

    grid2 = client.get(f"/api/journals/{jid}/grid").json()
    assert len(grid2["columns"]) == n_cols + 1
    assert grid2["columns"][-1]["id"] == col["id"]
    assert grid2["columns"][-1]["header_raw"] == "Занятие 11"
    assert grid2["columns"][-1]["lesson_no"] == 10
    assert all(len(s["cells"]) == n_cols + 1 for s in grid2["students"])
    new_cells = [s["cells"][-1] for s in grid2["students"]]
    assert all(c["column_id"] == col["id"] and c["values"] == [] for c in new_cells)

    # выставить оценку в новую колонку и проверить пересчёт
    st = grid2["students"][0]
    before = st["result"]["final_score"]
    cell_id = st["cells"][-1]["id"]
    r = client.patch(f"/api/cells/{cell_id}", json={"values": [5], "reviewed_by": "ui"})
    assert r.status_code == 200, r.text
    st_after = client.get(f"/api/journals/{jid}/grid").json()["students"][0]
    assert st_after["cells"][-1]["values"] == [5]
    assert st_after["result"]["final_score"] != before

    # удалить добавленную колонку
    r = client.delete(f"/api/columns/{col['id']}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["column_id"] == col["id"] and body["journal_id"] == jid
    assert body["cells"] == n_students and body["grades"] == 1
    assert body["columns"] == n_cols

    grid3 = client.get(f"/api/journals/{jid}/grid").json()
    assert len(grid3["columns"]) == n_cols
    assert [c["col_idx"] for c in grid3["columns"]] == list(range(n_cols))
    assert all(len(s["cells"]) == n_cols for s in grid3["students"])
    assert all(c["column_id"] != col["id"] for s in grid3["students"] for c in s["cells"])
    assert grid3["students"][0]["result"]["final_score"] == before

    # удалить колонку из середины: индексы и ячейки переиндексируются
    mid = grid3["columns"][3]
    r = client.delete(f"/api/columns/{mid['id']}")
    assert r.status_code == 200, r.text
    grid4 = client.get(f"/api/journals/{jid}/grid").json()
    assert len(grid4["columns"]) == n_cols - 1
    assert [c["col_idx"] for c in grid4["columns"]] == list(range(n_cols - 1))
    assert all(c["col_idx"] == i for s in grid4["students"] for i, c in enumerate(s["cells"]))
    assert all(c["column_id"] != mid["id"] for s in grid4["students"] for c in s["cells"])

    # ошибки
    assert client.delete(f"/api/columns/{mid['id']}").status_code == 404
    assert client.delete("/api/columns/999999").status_code == 404
    assert client.post("/api/journals/999999/columns", json={"kind": "lesson"}).status_code == 404
    assert client.post(f"/api/journals/{jid}/columns", json={"kind": "exam"}).status_code == 422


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


def test_delete_demo_journal_removes_data_but_keeps_fixture_photo(client):
    jid = _demo(client)
    grid = client.get(f"/api/journals/{jid}/grid").json()
    assert len(grid["students"]) == 12

    res = client.delete(f"/api/journals/{jid}")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["columns"] == 12 and body["cells"] > 0 and body["grades"] > 0
    assert body["students_deleted"] == 12
    assert client.get(f"/api/journals/{jid}/grid").status_code == 404
    assert client.get(f"/api/students/{grid['students'][0]['id']}/result").status_code == 404
    # фото эталона из репозитория не удаляется
    assert (ROOT / "photos" / "PXL_20261226_042526368.jpg").exists()


def test_upload_validation(client):
    r = client.post("/api/journals", data={"group": "X", "title": "T"},
                    files={"file": ("notes.txt", b"hello", "text/plain")})
    assert r.status_code == 400
    r = client.post("/api/journals", data={"group": "X", "title": "T"},
                    files={"file": ("empty.jpg", b"", "image/jpeg")})
    assert r.status_code == 400


def test_upload_photo_and_recognize_with_stub(client, monkeypatch, tmp_path):
    """Полный путь: загрузка фото -> sidecar JSON -> stub OCR -> сетка -> отчёт."""
    r = client.post(
        "/api/journals",
        data={"group": "311 нед", "title": "Фото 311 нед"},
        files={"file": (PHOTO.name, PHOTO.read_bytes(), "image/jpeg")},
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
            {"row_idx": 0, "col_idx": 2, "raw_text": "3", "confidence": 0.8},  # колонки нет — создастся
        ],
    }, ensure_ascii=False), encoding="utf-8")

    r = client.post(f"/api/journals/{jid}/recognize?sync=true")
    assert r.status_code == 200, r.text
    stats = r.json()["stats"]
    assert stats["students"] == 1 and stats["columns"] == 3

    grid = client.get(f"/api/journals/{jid}/grid").json()
    assert grid["journal"]["status"] == "recognized"
    st = grid["students"][0]
    assert st["cells"][0]["raw_text"] == "4+"
    assert st["cells"][0]["values"] == [4]
    assert st["cells"][1]["is_final"] is True and st["cells"][1]["values"] == [5]
    assert st["result"]["avg_regular"] == 3.5  # (4 + 3) / 2
    assert st["result"]["avg_final"] == 5.0
    assert st["result"]["final_score"] == 4.3  # (3.5 + 5.0) / 2 = 4.25 -> 4.3

    # кроп ячейки по bbox
    crop = client.get(f"/api/cells/{st['cells'][0]['id']}/crop")
    assert crop.status_code == 200
    assert crop.headers["content-type"] == "image/png"
    assert crop.content[:8] == b"\x89PNG\r\n\x1a\n"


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
    """Адаптер, возвращающий структуру с bbox; проверяем, что layout/red-колонки учитываются."""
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
    assert st["result"]["final_score"] == 4.5
    assert [c["is_final"] for c in grid["columns"]] == [False, True]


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
    assert r.status_code == 200
    assert r.json()["progress"] is None


def test_openapi_docs_available(client):
    assert client.get("/openapi.json").status_code == 200
    assert client.get("/docs").status_code == 200
