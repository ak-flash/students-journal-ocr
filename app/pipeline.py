"""Пайплайн распознавания: фото -> предобработка OpenCV -> OCR -> нормализация -> БД -> пересчёт."""
from __future__ import annotations

import inspect
import logging
import threading
import time
from typing import Any, Callable

from app.config import Settings, get_settings
from app.db import Journal, session_scope
from app.imaging import analyze_image
from app.ocr import get_ocr_adapter
from app.services import load_ocr_result

logger = logging.getLogger(__name__)

# Этапы распознавания (для индикатора прогресса в UI).
STAGE_LABELS: dict[str, str] = {
    "queued": "В очереди",
    "prepare": "Подготовка изображения",
    "ocr": "Ожидание ответа модели",
    "retry": "Повтор запроса к модели",
    "ensemble": "Опрос моделей",
    "merge": "Сверка ответов моделей",
    "save": "Сохранение и пересчёт",
    "done": "Готово",
    "error": "Ошибка",
}

# Прогресс живёт в памяти процесса: журнал распознаётся в том же процессе,
# что обслуживает HTTP-запросы (sync-запрос или BackgroundTasks). Завершённые
# записи хранятся ограниченное время (TTL), чтобы словарь не рос бесконечно.
_PROGRESS: dict[int, dict[str, Any]] = {}
_PROGRESS_LOCK = threading.Lock()
_PROGRESS_TTL_SECONDS = 3600.0
_PROGRESS_MAX_ENTRIES = 500

# Активные распознавания (защита от параллельного запуска одного журнала).
_ACTIVE_RECOGNITIONS: set[int] = set()
_ACTIVE_LOCK = threading.Lock()

ProgressCallback = Callable[[str, str], None]


def claim_recognition(journal_id: int) -> bool:
    """Занять слот распознавания журнала; False — журнал уже распознаётся."""
    with _ACTIVE_LOCK:
        if journal_id in _ACTIVE_RECOGNITIONS:
            return False
        _ACTIVE_RECOGNITIONS.add(journal_id)
        return True


def release_recognition(journal_id: int) -> None:
    with _ACTIVE_LOCK:
        _ACTIVE_RECOGNITIONS.discard(journal_id)


def is_recognition_active(journal_id: int) -> bool:
    with _ACTIVE_LOCK:
        return journal_id in _ACTIVE_RECOGNITIONS


def _prune_progress_locked(now: float) -> None:
    expired = [
        jid for jid, p in _PROGRESS.items()
        if not p.get("active") and p.get("finished_at") is not None
        and now - float(p["finished_at"]) > _PROGRESS_TTL_SECONDS
    ]
    for jid in expired:
        _PROGRESS.pop(jid, None)
    if len(_PROGRESS) <= _PROGRESS_MAX_ENTRIES:
        return
    finished = sorted(
        (jid, p) for jid, p in _PROGRESS.items() if not p.get("active")
    )
    for jid, _ in finished[: max(0, len(_PROGRESS) - _PROGRESS_MAX_ENTRIES)]:
        _PROGRESS.pop(jid, None)


def reset_progress(journal_id: int) -> None:
    now = time.time()
    with _PROGRESS_LOCK:
        _prune_progress_locked(now)
        _PROGRESS[journal_id] = {
            "stage": "queued",
            "label": STAGE_LABELS["queued"],
            "detail": "",
            "started_at": now,
            "updated_at": now,
            "active": True,
            "error": None,
            "finished_at": None,
        }


def update_progress(journal_id: int, stage: str, detail: str = "") -> None:
    with _PROGRESS_LOCK:
        _prune_progress_locked(time.time())
        p = _PROGRESS.get(journal_id)
        if p is None:
            reset_progress(journal_id)
            p = _PROGRESS[journal_id]
        p["stage"] = stage
        p["label"] = STAGE_LABELS.get(stage, stage)
        p["detail"] = detail
        p["updated_at"] = time.time()


def finish_progress(journal_id: int, *, error: str | None = None) -> None:
    with _PROGRESS_LOCK:
        p = _PROGRESS.get(journal_id)
        if p is None:
            return
        now = time.time()
        p["stage"] = "error" if error else "done"
        p["label"] = STAGE_LABELS[p["stage"]]
        p["detail"] = (error or "")[:300]
        p["active"] = False
        p["error"] = error
        p["updated_at"] = now
        p["finished_at"] = now


def clear_progress(journal_id: int) -> None:
    """Забыть прогресс журнала (например, при пересоздании записи с тем же id)."""
    with _PROGRESS_LOCK:
        _PROGRESS.pop(journal_id, None)


def get_recognition_progress(journal_id: int) -> dict[str, Any] | None:
    with _PROGRESS_LOCK:
        _prune_progress_locked(time.time())
        p = _PROGRESS.get(journal_id)
        if p is None:
            return None
        out = dict(p)
    out["elapsed_seconds"] = round(max(0.0, time.time() - out["started_at"]), 1)
    return out


def _call_recognize(
    adapter: Any, image_path: str, layout: Any, progress: ProgressCallback | None
) -> Any:
    """Вызвать ``adapter.recognize``; передать progress, если адаптер его принимает."""
    fn = adapter.recognize
    try:
        params = inspect.signature(fn).parameters
        accepts = "progress" in params or any(
            p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
        )
    except (TypeError, ValueError):
        accepts = False
    if accepts and progress is not None:
        return fn(image_path, layout=layout, progress=progress)
    return fn(image_path, layout=layout)


def recognize_journal(
    journal_id: int,
    *,
    adapter: Any | None = None,
    settings: Settings | None = None,
    use_imaging: bool = True,
    raise_on_error: bool = False,
) -> dict[str, Any]:
    """Распознать журнал: обновляет ``journals.status`` (processing -> recognized/failed).

    Возвращает статистику загрузки (колонки/студенты/счётчики/расхождения/предупреждения)
    либо ``{"error": ...}`` при ошибке (если ``raise_on_error=False``).
    """
    settings = settings or get_settings()
    reset_progress(journal_id)
    db = session_scope()
    try:
        journal = db.get(Journal, journal_id)
        if journal is None:
            raise ValueError(f"Журнал {journal_id} не найден")

        journal.status = "processing"
        db.commit()

        prep = layout = None
        if use_imaging and journal.photo_path:
            update_progress(journal_id, "prepare", "анализ фото и разметка страницы")
            try:
                prep, layout = analyze_image(journal.photo_path)
            except Exception as exc:  # изображение битое/недоступное — работаем без сетки
                logger.warning("Не удалось обработать изображение %s: %s", journal.photo_path, exc)
                prep = layout = None

        adapter = adapter or get_ocr_adapter(settings=settings)
        adapter_label = getattr(adapter, "label", None) or getattr(adapter, "name", None) or "OCR"
        update_progress(journal_id, "ocr", f"модель: {adapter_label}")

        def _progress(stage: str, detail: str = "") -> None:
            update_progress(journal_id, stage, detail)

        ocr = (
            _call_recognize(adapter, journal.photo_path, layout, _progress)
            if journal.photo_path
            else None
        )
        if ocr is None:
            from app.ocr.base import OcrResult

            ocr = OcrResult(engine=getattr(adapter, "name", "none"))

        update_progress(journal_id, "save", "запись счётчиков оценок и пересчёт итогов")
        stats = load_ocr_result(db, journal, ocr, layout=layout, settings=settings)
        journal.status = "recognized"
        db.commit()
        stats["status"] = "recognized"
        finish_progress(journal_id)
        return stats
    except Exception as exc:
        logger.exception("Ошибка распознавания журнала %s", journal_id)
        db.rollback()
        try:
            journal = db.get(Journal, journal_id)
            if journal is not None:
                journal.status = "failed"
                db.commit()
        except Exception:  # pragma: no cover
            db.rollback()
        finish_progress(journal_id, error=str(exc))
        if raise_on_error:
            raise
        return {"error": str(exc), "status": "failed"}
    finally:
        db.close()


def recognize_journal_task(journal_id: int) -> None:
    """Обёртка для FastAPI BackgroundTasks: своя сессия, ошибки только логируются."""
    try:
        result = recognize_journal(journal_id, raise_on_error=False)
        if result.get("error"):
            logger.error("Журнал %s: распознавание не удалось: %s", journal_id, result["error"])
    finally:
        release_recognition(journal_id)
