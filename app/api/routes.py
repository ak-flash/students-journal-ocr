"""HTTP API сервиса (раздел 2.5 плана)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.schemas import (
    CompareRequest,
    CountsPatch,
    JournalCreated,
    RecalcResponse,
)
from app.config import BASE_DIR, Settings, get_settings
from app.db import Journal, Student, get_db
from app.environment import collect_environment_status
from app.ocr.probe import probe_providers
from app.export import compare_reports, report_to_csv, report_to_json, report_to_xlsx
from app.pipeline import (
    clear_progress,
    get_recognition_progress,
    recognize_journal,
    recognize_journal_task,
    reset_progress,
)
from app.services import (
    _result_to_dict,
    build_grid,
    build_report,
    delete_journal,
    get_or_create_group,
    load_reference,
    recalc_journal,
    remove_student_from_journal,
    set_student_counts,
    student_result,
)

router = APIRouter(prefix="/api", tags=["api"])

ALLOWED_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
DEMO_REFERENCE = BASE_DIR / "fixtures" / "reference_311.json"


def _resolve_photo(photo_path: str | None) -> Path | None:
    if not photo_path:
        return None
    p = Path(photo_path)
    if not p.is_absolute():
        p = BASE_DIR / p
    return p if p.exists() else None


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/status")
def environment_status() -> dict[str, Any]:
    """Готовность окружения: БД, файлы, OCR-движок и модель (для индикатора в UI)."""
    return collect_environment_status(get_settings())


@router.post("/status/probe")
def environment_probe() -> dict[str, Any]:
    """Активная проверка провайдеров: крошечное фото + JSON каждому настроенному API.

    Расходует один запрос на модель (у бесплатных моделей — из дневного лимита),
    поэтому вызывается только по действию пользователя.
    """
    return probe_providers(get_settings())


# --------------------------------------------------------------------------- #
# Журналы
# --------------------------------------------------------------------------- #

@router.get("/journals")
def list_journals(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    journals = db.scalars(select(Journal).order_by(Journal.id.desc())).all()
    return [
        {
            "id": j.id,
            "group": j.group.name if j.group else None,
            "title": j.title,
            "status": j.status,
            "uploaded_at": j.uploaded_at.isoformat() if j.uploaded_at else None,
            "has_photo": bool(j.photo_path),
        }
        for j in journals
    ]


@router.post("/journals", response_model=JournalCreated, status_code=201)
async def upload_journal(
    file: UploadFile = File(..., description="Фото журнала"),
    group: str = Form("Без группы"),
    title: str = Form(""),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> JournalCreated:
    suffix = Path(file.filename or "photo.jpg").suffix.lower()
    if suffix not in ALLOWED_IMAGE_EXT:
        raise HTTPException(status_code=400, detail=f"Неподдерживаемый формат файла: {suffix}")

    grp = get_or_create_group(db, group)
    journal = Journal(
        group_id=grp.id,
        title=(title or f"Журнал {group}").strip(),
        status="uploaded",
    )
    db.add(journal)
    db.flush()

    upload_dir = settings.upload_path
    upload_dir.mkdir(parents=True, exist_ok=True)
    dest = upload_dir / f"journal_{journal.id}{suffix}"
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Пустой файл")
    dest.write_bytes(content)
    journal.photo_path = str(dest)
    db.commit()
    clear_progress(journal.id)
    return JournalCreated(id=journal.id, group=grp.name, title=journal.title, status=journal.status)


@router.post("/journals/demo", response_model=JournalCreated, status_code=201)
def create_demo_journal(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> JournalCreated:
    """Загрузить эталонный ручной разбор 311 нед (демо без OCR/GPU)."""
    if not DEMO_REFERENCE.exists():
        raise HTTPException(status_code=404, detail="fixtures/reference_311.json не найден")
    ref = json.loads(DEMO_REFERENCE.read_text(encoding="utf-8"))
    journal = load_reference(db, ref)
    db.commit()
    clear_progress(journal.id)
    return JournalCreated(id=journal.id, group=journal.group.name, title=journal.title, status=journal.status)


@router.post("/journals/from-reference", response_model=JournalCreated, status_code=201)
def create_journal_from_reference(
    payload: dict[str, Any],
    db: Session = Depends(get_db),
) -> JournalCreated:
    """Загрузить произвольный ручной разбор в формате reference_*.json."""
    if not payload.get("columns") or not payload.get("students"):
        raise HTTPException(status_code=400, detail="Нужны поля columns и students")
    journal = load_reference(db, payload)
    db.commit()
    clear_progress(journal.id)
    return JournalCreated(id=journal.id, group=journal.group.name, title=journal.title, status=journal.status)


@router.get("/journals/{journal_id}")
def get_journal(journal_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    j = db.get(Journal, journal_id)
    if j is None:
        raise HTTPException(status_code=404, detail="Журнал не найден")
    return {
        "id": j.id, "group": j.group.name if j.group else None, "title": j.title,
        "status": j.status, "photo_path": j.photo_path,
        "uploaded_at": j.uploaded_at.isoformat() if j.uploaded_at else None,
    }


@router.delete("/journals/{journal_id}")
def delete_journal_endpoint(journal_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Удалить журнал со всеми колонками, ячейками, оценками, итогами и фото."""
    try:
        res = delete_journal(db, journal_id)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    db.commit()
    photo = _resolve_photo(res.pop("photo_path", None))
    upload_root = get_settings().upload_path.resolve()
    # Удаляем только загруженные файлы: фото эталона из fixtures/photos не трогаем.
    if photo is not None and photo.resolve().is_relative_to(upload_root):
        try:
            photo.unlink()
        except OSError:
            pass
    clear_progress(journal_id)
    return res


@router.post("/journals/{journal_id}/recognize")
def start_recognition(
    journal_id: int,
    background_tasks: BackgroundTasks,
    sync: bool = Query(False, description="Выполнить синхронно (для отладки/тестов)"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    j = db.get(Journal, journal_id)
    if j is None:
        raise HTTPException(status_code=404, detail="Журнал не найден")
    if sync:
        result = recognize_journal(journal_id, raise_on_error=False)
        if result.get("error"):
            raise HTTPException(status_code=502, detail=result["error"])
        return {"status": "recognized", "stats": result}
    j.status = "processing"
    db.commit()
    reset_progress(journal_id)
    background_tasks.add_task(recognize_journal_task, journal_id)
    return {"status": "processing"}


@router.get("/journals/{journal_id}/progress")
def get_progress(journal_id: int) -> dict[str, Any]:
    """Текущий этап распознавания журнала (для индикатора прогресса в UI)."""
    return {"journal_id": journal_id, "progress": get_recognition_progress(journal_id)}


@router.get("/journals/{journal_id}/grid")
def get_grid(journal_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        return build_grid(db, journal_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/journals/{journal_id}/recalc", response_model=RecalcResponse)
def recalc(journal_id: int, db: Session = Depends(get_db)) -> RecalcResponse:
    j = db.get(Journal, journal_id)
    if j is None:
        raise HTTPException(status_code=404, detail="Журнал не найден")
    rows = recalc_journal(db, journal_id)
    db.commit()
    return RecalcResponse(journal_id=journal_id, students=len(rows))


@router.get("/journals/{journal_id}/report")
def get_report(
    journal_id: int,
    format: str = Query("json", pattern="^(json|csv|xlsx)$"),
    db: Session = Depends(get_db),
) -> Response:
    j = db.get(Journal, journal_id)
    if j is None:
        raise HTTPException(status_code=404, detail="Журнал не найден")
    report = build_report(db, journal_id)
    stem = f"report_journal_{journal_id}"
    if format == "json":
        return JSONResponse(content=report, headers={
            "Content-Disposition": f'inline; filename="{stem}.json"',
        })
    if format == "csv":
        return Response(
            content=report_to_csv(report), media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{stem}.csv"'},
        )
    return Response(
        content=report_to_xlsx(report),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{stem}.xlsx"'},
    )


@router.post("/journals/{journal_id}/compare")
def compare_journal(
    journal_id: int,
    body: CompareRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Сравнить журнал (результат OCR) с эталонным журналом."""
    if db.get(Journal, journal_id) is None or db.get(Journal, body.reference_id) is None:
        raise HTTPException(status_code=404, detail="Журнал не найден")
    ref = build_report(db, body.reference_id)
    cand = build_report(db, journal_id)
    return compare_reports(ref, cand)


@router.get("/journals/{journal_id}/photo")
def get_photo(journal_id: int, db: Session = Depends(get_db)) -> FileResponse:
    j = db.get(Journal, journal_id)
    if j is None:
        raise HTTPException(status_code=404, detail="Журнал не найден")
    p = _resolve_photo(j.photo_path)
    if p is None:
        raise HTTPException(status_code=404, detail="Фото не найдено")
    return FileResponse(p)


@router.get("/journals/{journal_id}/export.csv")
def export_csv_flat(journal_id: int, db: Session = Depends(get_db)) -> Response:
    """Плоский CSV (как в отчёте) — дублирует /report?format=csv для удобства."""
    return get_report(journal_id, format="csv", db=db)


# --------------------------------------------------------------------------- #
# Счётчики и студенты
# --------------------------------------------------------------------------- #

@router.patch("/journals/{journal_id}/students/{student_id}/counts")
def patch_student_counts(
    journal_id: int,
    student_id: int,
    body: CountsPatch,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Сохранить количества оценок студента и пересчитать средние/итог."""
    try:
        row = set_student_counts(db, journal_id, student_id, body.model_dump())
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    res = _result_to_dict(row)
    assert res is not None
    return {"journal_id": journal_id, "student_id": student_id, **res}


@router.delete("/journals/{journal_id}/students/{student_id}")
def delete_journal_student(
    journal_id: int,
    student_id: int,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Убрать студента из журнала (ошибочно распознанная строка) и пересчитать итоги."""
    try:
        res = remove_student_from_journal(db, journal_id, student_id)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    db.commit()
    return res


@router.get("/students/{student_id}/result")
def get_student_result(
    student_id: int,
    journal_id: int | None = Query(None),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if db.get(Student, student_id) is None:
        raise HTTPException(status_code=404, detail="Студент не найден")
    res = student_result(db, student_id, journal_id=journal_id)
    if res is None:
        raise HTTPException(status_code=404, detail="Результатов пока нет")
    return res
