"""Production logs carry no error text that can hold saved data (tracker row 78).

The made-up title sits in a database error's DETAIL line and parameters, as a failing
save of a calendar event would put it there.
"""

from __future__ import annotations

import io
import logging
import sys
from types import SimpleNamespace

import asyncpg.exceptions as pg
import httpx
import pytest
import sqlalchemy.exc
import structlog

from app.core.redact import SCRUBBED_LOGGERS, SafeExceptionFilter

T = "Zebra Recital Xq7"


def db_error() -> sqlalchemy.exc.IntegrityError:
    orig = pg.CheckViolationError.new(
        {
            "M": 'new row for relation "events" violates check constraint "ck_events_kind"',
            "D": f"Failing row contains ({T}, x)",
            "C": "23514",
            "n": "ck_events_kind",
            "S": "ERROR",
        }
    )
    return sqlalchemy.exc.IntegrityError("INSERT INTO events (title) VALUES ($1)", (T,), orig)


def raised() -> sqlalchemy.exc.IntegrityError:
    try:
        raise db_error()
    except sqlalchemy.exc.IntegrityError as e:
        return e


@pytest.fixture(autouse=True)
def _loggers_enabled():
    """Alembic's fileConfig (run by the integration fixtures) disables loggers that
    already exist; these tests read uvicorn's and Celery's."""
    from app.core.redact import SCRUBBED_LOGGERS

    loggers = [logging.getLogger(name) for name in SCRUBBED_LOGGERS]
    saved = [lg.disabled for lg in loggers]
    for lg in loggers:
        lg.disabled = False
    yield
    for lg, was in zip(loggers, saved, strict=True):
        lg.disabled = was


@pytest.fixture(autouse=True)
def _restore_logging():
    saved = structlog.get_config()
    yield
    structlog.reset_defaults()
    structlog.configure(**saved)
    handlers = [h for name in SCRUBBED_LOGGERS for h in logging.getLogger(name).handlers]
    for handler in [*handlers, logging.lastResort]:
        if handler is None:
            continue
        for f in list(handler.filters):
            if isinstance(f, SafeExceptionFilter):
                handler.removeFilter(f)


def _structlog_lines(env: str, capsys) -> str:
    from app.core.logging import configure_logging

    configure_logging(env)
    log = structlog.get_logger("scrub-test")
    log.error("save_failed", error=raised())
    try:
        raise db_error()
    except sqlalchemy.exc.IntegrityError:
        log.exception("save_failed_with_traceback")
    return capsys.readouterr().out


def _uvicorn_line(env: str) -> str:
    from app.core.logging import configure_logging

    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    uvicorn_error = logging.getLogger("uvicorn.error")
    uvicorn_error.addHandler(handler)
    try:
        configure_logging(env)
        err = raised()
        exc_info = (type(err), err, err.__traceback__)
        uvicorn_error.error("Exception in ASGI application", exc_info=exc_info)
    finally:
        uvicorn_error.removeHandler(handler)
    return stream.getvalue()


def test_production_structlog_lines_have_no_title(capsys):
    out = _structlog_lines("production", capsys)
    assert T not in out
    assert "CheckViolationError" in out
    assert '"exception"' in out and "test_log_scrub.py" in out


def test_production_uvicorn_line_has_no_title():
    out = _uvicorn_line("production")
    assert T not in out
    assert "CheckViolationError" in out and "test_log_scrub.py" in out


def test_last_resort_has_filter():
    from app.core.logging import configure_logging

    configure_logging("production")
    assert any(isinstance(f, SafeExceptionFilter) for f in logging.lastResort.filters)


def test_dev_keeps_everything(capsys):
    assert T in _structlog_lines("dev", capsys)
    assert T in _uvicorn_line("dev")


async def test_500_handler_line_has_no_title(capsys):
    from app.core.logging import configure_logging
    from app.main import create_app

    app = create_app()
    configure_logging("production")

    @app.get("/boom-row-78")
    async def boom():
        raise db_error()

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        r = await client.get("/boom-row-78")
    assert r.status_code == 500
    out = capsys.readouterr().out
    assert "unhandled_exception" in out
    assert T not in out


def test_worker_logging_setup_scrubs(monkeypatch):
    import app.workers.celery_app as celery_module

    monkeypatch.setattr(celery_module, "get_settings", lambda: SimpleNamespace(env="production"))
    root = logging.getLogger()
    handler = logging.StreamHandler(sys.stderr)
    root.addHandler(handler)
    try:
        celery_module.on_after_setup_logger(logger=root)
        assert any(isinstance(f, SafeExceptionFilter) for f in handler.filters)
    finally:
        root.removeHandler(handler)


@pytest.mark.parametrize(("env", "hidden"), [("production", True), ("test", False)])
def test_engine_hides_parameters_outside_dev_and_test(monkeypatch, env, hidden):
    import app.core.database as database

    monkeypatch.setattr(database, "_engine", None)
    monkeypatch.setattr(
        database,
        "get_settings",
        lambda: SimpleNamespace(env=env, database_url="postgresql+asyncpg://u:p@localhost/db"),
    )
    engine = database.get_engine()
    try:
        assert engine.sync_engine.hide_parameters is hidden
    finally:
        monkeypatch.setattr(database, "_engine", None)


def test_billiard_multiprocessing_handler_gets_the_filter():
    """Celery gives billiard's `multiprocessing` logger its own handler (propagate off)."""
    from app.core.logging import configure_logging

    mp = logging.getLogger("multiprocessing")
    handler = logging.StreamHandler(io.StringIO())
    mp.addHandler(handler)
    try:
        configure_logging("production")
        assert any(isinstance(f, SafeExceptionFilter) for f in handler.filters)
    finally:
        mp.removeHandler(handler)


@pytest.mark.parametrize("env", ["dev", "test"])
def test_laptop_and_tests_keep_the_sql_and_values(capsys, env):
    """`error=e` shows what `str(e)` showed before: SQL and parameters too."""
    from app.core.logging import configure_logging

    configure_logging(env)
    structlog.get_logger("scrub-test").error("save_failed", error=raised())
    out = capsys.readouterr().out
    assert "[SQL:" in out and "[parameters:" in out and T in out
