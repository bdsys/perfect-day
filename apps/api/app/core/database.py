from __future__ import annotations

from collections.abc import AsyncGenerator

import sqlalchemy.ext.asyncio as sa_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.redact import scrubbing_on

_engine = None
_session_factory = None


def get_engine():
    global _engine
    if _engine is None:
        settings = get_settings()
        # Looked up on the module at call time, so the engine is traced once telemetry
        # (row 81) has instrumented SQLAlchemy. Never call this first inside
        # suppress_instrumentation(): the engine would then trace no queries, ever. The
        # pool's name labels its metrics; without one they would carry the database's
        # address.
        _engine = sa_asyncio.create_async_engine(
            settings.database_url,
            pool_logging_name="app",
            echo=settings.env == "dev",
            # Saved values stay out of error text outside dev and test (row 78).
            hide_parameters=scrubbing_on(settings.env),
            pool_pre_ping=True,
            pool_size=10,
            max_overflow=20,
        )
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            get_engine(), expire_on_commit=False, class_=AsyncSession
        )
    return _session_factory


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """One session per request, committed when the endpoint returns.

    Always use it as `Depends(get_db, scope="function")`. Without that scope
    FastAPI runs the commit after the response is sent, so a client can be
    told "saved" before the data is saved, or when saving fails (D-8).
    """
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def dispose_engine() -> None:
    """Close the pool and forget the engine.

    For one-off scripts that run the app's async code in their own event loop
    (the admin CLI): the next caller gets a fresh engine on its own loop.
    """
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None
