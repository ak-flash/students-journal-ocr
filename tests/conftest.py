"""Общие фикстуры тестов: изолированная SQLite-БД и TestClient."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture()
def db_session(tmp_path, monkeypatch):
    """Чистая in-memory SQLite-сессия (создаёт таблицы через metadata)."""
    from sqlalchemy.orm import sessionmaker

    from app.db import Base, make_engine

    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """TestClient с отдельной файловой SQLite-БД и временными каталогами."""
    from app.config import get_settings

    db_file = tmp_path / "test.sqlite3"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("OCR_BACKEND", "stub")
    get_settings.cache_clear()

    from app.db import session as dbs
    from app.db import Base

    dbs.reset_engine()
    engine = dbs.get_engine()
    Base.metadata.create_all(engine)

    from app.api.main import create_app

    app = create_app()
    with TestClient(app) as c:
        yield c

    dbs.reset_engine()
    get_settings.cache_clear()
