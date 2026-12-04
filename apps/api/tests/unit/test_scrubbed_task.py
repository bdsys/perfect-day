"""A failing or retrying task leaves no saved data in Celery's own lines (tracker row 78).

Celery turns the exception into text before it logs (`celery/app/trace.py`), so the
task itself hands Celery an error whose text is already safe. Runs through Celery's
real tracer, so Celery's failure and retry lines are the ones checked.
"""

from __future__ import annotations

import logging
import uuid
from types import SimpleNamespace

import asyncpg.exceptions as pg
import pytest
import sqlalchemy.exc
from celery.app.trace import build_tracer

import app.workers.scrubbed_task as scrubbed_task
from app.workers.celery_app import celery_app
from app.workers.scrubbed_task import ScrubbedTask

T = "Zebra Recital Xq7"


def db_error() -> sqlalchemy.exc.IntegrityError:
    orig = pg.CheckViolationError.new(
        {
            "M": 'new row for relation "events" violates check constraint "ck_events_kind"',
            "D": f"Failing row contains ({T}, x)",
            "C": "23514",
            "S": "ERROR",
        }
    )
    return sqlalchemy.exc.IntegrityError("INSERT INTO events (title) VALUES ($1)", (T,), orig)


@celery_app.task(name="tests.row78.fails", bind=True)
def fails(self):
    raise db_error()


@celery_app.task(name="tests.row78.retries", bind=True, max_retries=3)
def retries(self):
    try:
        raise db_error()
    except sqlalchemy.exc.IntegrityError as exc:
        raise self.retry(exc=exc, countdown=0) from exc


def _env(monkeypatch, env: str) -> None:
    monkeypatch.setattr(scrubbed_task, "get_settings", lambda: SimpleNamespace(env=env))


def _run(task, caplog, retries_so_far: int = 0) -> str:
    tracer = build_tracer(task.name, task, app=celery_app, store_errors=False)
    with caplog.at_level(logging.INFO, logger="celery.app.trace"):
        task_id = str(uuid.uuid4())
        tracer(task_id, (), {}, {"id": task_id, "retries": retries_so_far})
    formatter = logging.Formatter()
    return "\n".join(formatter.format(r) + str(getattr(r, "data", "")) for r in caplog.records)


def test_failure_line_has_no_title(monkeypatch, caplog):
    _env(monkeypatch, "production")
    out = _run(fails, caplog)
    assert "CheckViolationError" in out
    assert T not in out


def test_retry_line_has_no_title(monkeypatch, caplog):
    _env(monkeypatch, "production")
    monkeypatch.setattr("celery.canvas.Signature.apply_async", lambda *a, **k: None)
    out = _run(retries, caplog)
    assert "retry" in out
    assert T not in out


def test_final_failure_after_retries_has_no_title_and_is_not_wrapped_twice(monkeypatch, caplog):
    _env(monkeypatch, "production")
    out = _run(retries, caplog, retries_so_far=3)  # over max_retries: Celery raises exc
    assert "CheckViolationError" in out
    assert T not in out
    assert "ScrubbedError: ScrubbedError" not in out


def test_dev_unchanged(monkeypatch, caplog):
    _env(monkeypatch, "dev")
    assert T in _run(fails, caplog)


def test_results_not_kept_and_every_task_scrubs():
    assert celery_app.conf.task_ignore_result is True
    assert not celery_app.conf.task_track_started
    app_tasks = [t for name, t in celery_app.tasks.items() if name.startswith("app.")]
    assert app_tasks
    assert all(isinstance(t, ScrubbedTask) for t in app_tasks)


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
def _tasks_loaded():
    celery_app.loader.import_default_modules()


def test_task_out_of_retries_logs_where_it_broke(monkeypatch, caplog, capsys):
    """The retried error's own traceback (the task body's file and line) is logged, safe."""
    import structlog

    from app.core.logging import configure_logging

    saved = structlog.get_config()
    _env(monkeypatch, "production")
    configure_logging("production")
    try:
        _run(retries, caplog, retries_so_far=3)
        out = capsys.readouterr().out
    finally:
        structlog.reset_defaults()
        structlog.configure(**saved)
    assert "task_failed" in out
    assert "test_scrubbed_task.py" in out and "in retries" in out
    assert T not in out
