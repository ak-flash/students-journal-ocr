"""Безопасная работа с путями к файлам журналов.

Фото журнала может лежать только в разрешённых каталогах: ``fixtures/`` (эталоны)
и ``UPLOAD_DIR`` (загруженные пользователем файлы). Любой путь вне этих корней
(в том числе ``../`` и произвольные абсолютные пути) отклоняется.
"""
from __future__ import annotations

from pathlib import Path

from app.config import BASE_DIR, Settings, get_settings

FIXTURES_DIR = BASE_DIR / "fixtures"


def allowed_photo_roots(settings: Settings | None = None) -> tuple[Path, ...]:
    settings = settings or get_settings()
    roots: list[Path] = []
    for root in (FIXTURES_DIR, settings.upload_path):
        try:
            roots.append(root.resolve())
        except OSError:  # pragma: no cover - защита от нестандартной ФС
            continue
    return tuple(roots)


def resolve_photo(
    photo_path: str | Path | None,
    settings: Settings | None = None,
) -> Path | None:
    """Вернуть существующий файл фото, только если он внутри разрешённых корней."""
    if not photo_path:
        return None
    raw = Path(photo_path)
    try:
        candidate = raw if raw.is_absolute() else (BASE_DIR / raw)
        resolved = candidate.resolve()
    except (OSError, ValueError):
        return None
    if not resolved.is_file():
        return None
    if not any(resolved.is_relative_to(root) for root in allowed_photo_roots(settings)):
        return None
    return resolved


def ensure_allowed_photo(
    photo_path: str | Path | None,
    settings: Settings | None = None,
) -> str | None:
    """Проверить путь к фото для сохранения в БД (ValueError при нарушении)."""
    if not photo_path:
        return None
    resolved = resolve_photo(photo_path, settings=settings)
    if resolved is None:
        raise ValueError("Недопустимый или несуществующий путь к фото журнала")
    return str(resolved)
