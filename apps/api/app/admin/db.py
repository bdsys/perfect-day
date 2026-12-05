"""The admin panel's database session: sync, as admin_ops is (tracker row 62).

Routes are plain `def`, which FastAPI runs in a thread pool. A small pool: one person
uses the panel.
"""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

_engine: Engine | None = None
_factory: sessionmaker[Session] | None = None


def get_sync_engine() -> Engine:
    global _engine, _factory
    if _engine is None:
        _engine = create_engine(
            get_settings().database_url_sync, pool_pre_ping=True, pool_size=2, max_overflow=2
        )
        _factory = sessionmaker(bind=_engine, autoflush=False, expire_on_commit=False)
    return _engine


def get_sync_session() -> Iterator[Session]:
    get_sync_engine()
    assert _factory is not None
    with _factory() as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise


def reset_sync_engine() -> None:
    """For tests that point the panel at another database."""
    global _engine, _factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _factory = None
