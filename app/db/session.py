"""Подключение к БД, фабрика сессий."""
from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings


def make_engine(database_url: str) -> Engine:
    kwargs: dict = {"pool_pre_ping": True, "future": True}
    if database_url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 15}
        # Для in-memory SQLite нужен StaticPool, чтобы все сессии видели одну БД.
        if ":memory:" in database_url or database_url.endswith("sqlite://"):
            from sqlalchemy.pool import StaticPool

            kwargs["poolclass"] = StaticPool
    engine = create_engine(database_url, **kwargs)

    if database_url.startswith("sqlite"):
        is_memory = ":memory:" in database_url or database_url.endswith("sqlite://")

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _record):  # pragma: no cover - тонкая обвязка
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA busy_timeout=15000")
            if not is_memory:
                # synchronous — настройка соединения; WAL (режим файла БД) выставлен один раз ниже.
                cur.execute("PRAGMA synchronous=NORMAL")
            cur.close()

        if not is_memory:
            # journal_mode=WAL сохраняется в файле БД, поэтому достаточно выставить его
            # один раз при создании engine, а не на каждом новом соединении.
            with engine.connect() as conn:
                conn.exec_driver_sql("PRAGMA journal_mode=WAL")

    return engine


def ensure_sqlite_dir(database_url: str) -> None:
    """Создать каталог для файла SQLite, если его ещё нет."""
    if not database_url.startswith("sqlite:///"):
        return
    raw = database_url[len("sqlite:///"):].split("?")[0]
    if raw and raw != ":memory:":
        p = Path(raw)
        if not p.is_absolute():
            p = Path(__file__).resolve().parent.parent.parent / p
        p.parent.mkdir(parents=True, exist_ok=True)


_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None
_ENGINE_LOCK = threading.Lock()


def get_engine() -> Engine:
    global _engine, _SessionLocal
    if _engine is None:
        with _ENGINE_LOCK:
            if _engine is None:
                url = get_settings().database_url
                ensure_sqlite_dir(url)
                engine = make_engine(url)
                _SessionLocal = sessionmaker(
                    bind=engine, autoflush=False, expire_on_commit=False, future=True
                )
                _engine = engine
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    get_engine()
    assert _SessionLocal is not None
    return _SessionLocal


def reset_engine() -> None:
    """Сбросить глобальный engine (для тестов)."""
    global _engine, _SessionLocal
    with _ENGINE_LOCK:
        if _engine is not None:
            _engine.dispose()
        _engine = None
        _SessionLocal = None


def session_scope() -> Session:
    return get_session_factory()()


def get_db() -> Iterator[Session]:
    db = session_scope()
    try:
        yield db
    finally:
        db.close()
