from __future__ import annotations

import logging
import re
from collections.abc import MutableMapping
from typing import Any

# Link-only pages are reached by a token in the path: /v1/public/{token}/...
# Anyone holding the token can use it for months, so it must never reach a log.
# Diary-invite tokens (/v1/invitations/{token}) are single-use and stay logged.
_PUBLIC_TOKEN = re.compile(r"^(/v1/public/)[^/?]+(?:\?.*)?")
# Row 127: the unsubscribe link's signature never expires, and it rides in the query.
_UNSUBSCRIBE = re.compile(r"^(/v1/email/unsubscribe)\?.*")


def redact_path(path: str) -> str:
    path = _PUBLIC_TOKEN.sub(lambda m: m.group(1) + "[redacted]", path, count=1)
    return _UNSUBSCRIBE.sub(lambda m: m.group(1) + "?[redacted]", path, count=1)


class PublicTokenAccessFilter(logging.Filter):
    """Rewrites the request path in uvicorn's access log record (args[2])."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) > 2 and isinstance(args[2], str):
            record.args = (*args[:2], redact_path(args[2]), *args[3:])
        return True


class PublicTokenArgsFilter(logging.Filter):
    """Redacts every string argument of a record: slowapi logs the request path when a
    limit is hit ("ratelimit %s (%s) exceeded at endpoint: %s") for URL-keyed limiters."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple):
            record.args = tuple(redact_path(a) if isinstance(a, str) else a for a in args)
        if isinstance(record.msg, str):
            record.msg = redact_path(record.msg)
        return True


# --- Errors (tracker row 78) -------------------------------------------------------
# A database error's text can hold the values being saved (an event's title, place or
# notes): asyncpg adds a DETAIL line ("Failing row contains (...)"), SQLAlchemy adds the
# parameters, and data errors put the value in the first line. Outside dev and test,
# logs and saved errors keep only what `safe_error_text` lets through.

_MAX_MESSAGE = 500
_URL_TAIL = re.compile(r"(https?://[^\s?#'\"]+)[?#][^\s'\"]*")
_CHAIN_CAUSE = "\nThe above exception was the direct cause of the following exception:\n\n"
_CHAIN_CONTEXT = "\nDuring handling of the above exception, another exception occurred:\n\n"


class ScrubbedError(Exception):
    """An error whose text is already safe (from `safe_error_text`); never cut again."""


def scrubbing_on(env: str) -> bool:
    """Full error text only on the laptop and in tests; anything else is scrubbed."""
    return env not in ("dev", "test")


def _postgres_error(exc: BaseException) -> BaseException | None:
    import asyncpg.exceptions  # type: ignore[import-untyped]  # noqa: PLC0415

    # SQLAlchemy keeps the driver's error in `.orig`; its asyncpg adapter keeps asyncpg's
    # in `__cause__`. Other chains (`raise X from db_error`) are not database errors.
    seen: set[int] = set()
    current: BaseException | None = exc
    via_orig = False
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, asyncpg.exceptions.PostgresError):
            return current
        orig = getattr(current, "orig", None)
        if isinstance(orig, BaseException):
            current, via_orig = orig, True
        else:
            # SQLAlchemy's own driver adapter errors also hold asyncpg's in `__cause__`.
            from_sqlalchemy = type(current).__module__.startswith("sqlalchemy")
            current = current.__cause__ if via_orig or from_sqlalchemy else None
    return None


def _database_text(pg: BaseException) -> str:
    sqlstate = getattr(pg, "sqlstate", "") or ""
    if sqlstate.startswith("23"):  # integrity: the first line names the rule, no values
        first = (str(pg.args[0] if pg.args else "").splitlines() or [""])[0]
        return f"{type(pg).__name__}: {first}"
    parts = [type(pg).__name__, sqlstate]
    for name in ("table_name", "column_name", "constraint_name"):
        value = getattr(pg, name, None)
        if value:
            parts.append(f"{name.removesuffix('_name')}={value}")
    return " ".join(p for p in parts if p)


def safe_error_text(exc: BaseException) -> str:
    """`"<TypeName>: <message>"`, minus the parts that can hold saved data."""
    # It runs inside log calls, filters and `except` blocks: it must never raise, or the
    # raw error would ride along as the new error's context.
    try:
        return _safe_error_text(exc)
    except Exception:
        return type(exc).__name__


def _safe_error_text(exc: BaseException) -> str:
    if isinstance(exc, ScrubbedError):
        return str(exc)
    pg = _postgres_error(exc)
    if pg is not None:
        text = _database_text(pg)
        return text if pg is exc else f"{type(exc).__name__}: {text}"
    from pydantic import ValidationError  # noqa: PLC0415

    if isinstance(exc, ValidationError):
        message = "; ".join(
            f"{'.'.join(map(str, e['loc']))}: {e['msg']}"
            for e in exc.errors(include_input=False, include_url=False, include_context=False)
        )
    else:
        message = str(exc)
    message = _URL_TAIL.sub(r"\1", message)[:_MAX_MESSAGE]
    return f"{type(exc).__name__}: {message}" if message else type(exc).__name__


def safe_traceback(exc: BaseException) -> str:
    """The traceback's frames (no local variables) for the whole chain, each error line safe."""
    try:
        return _safe_traceback(exc)
    except Exception:
        return safe_error_text(exc)


def _safe_traceback(exc: BaseException) -> str:
    import traceback  # noqa: PLC0415

    chain: list[tuple[BaseException, str]] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    joiner = ""
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        chain.append((current, joiner))
        if current.__cause__ is not None:
            current, joiner = current.__cause__, _CHAIN_CAUSE
        elif current.__context__ is not None and not current.__suppress_context__:
            current, joiner = current.__context__, _CHAIN_CONTEXT
        else:
            current = None
    out: list[str] = []
    for error, joiner in reversed(chain):
        frames = traceback.extract_tb(error.__traceback__)
        if frames:
            out.append("Traceback (most recent call last):\n")
            out.extend(traceback.format_list(frames))
        out.append(safe_error_text(error) + "\n")
        if joiner:
            out.append(joiner)
    return "".join(out).rstrip("\n")


def _exception_of(exc_info: object) -> BaseException | None:
    import sys  # noqa: PLC0415

    if isinstance(exc_info, BaseException):
        return exc_info
    if isinstance(exc_info, tuple) and len(exc_info) == 3:
        return exc_info[1] if isinstance(exc_info[1], BaseException) else None
    if exc_info is True:
        return sys.exc_info()[1]
    return None


def _safe_value(value: object) -> object:
    return safe_error_text(value) if isinstance(value, BaseException) else value


def scrub_exceptions(
    logger: object, method_name: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    """structlog processor: errors become safe text; `exc_info` becomes a safe traceback."""
    if "exc_info" in event_dict:
        exc = _exception_of(event_dict.pop("exc_info"))
        if exc is not None:
            event_dict["exception"] = safe_traceback(exc)
    for key, value in event_dict.items():
        event_dict[key] = _safe_value(value)
    return event_dict


class SafeExceptionFilter(logging.Filter):
    """For stdlib handlers (uvicorn, Celery, SQLAlchemy): the traceback the formatter prints
    is the safe one, and error objects among the arguments become safe text."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.exc_info and record.exc_info[1] is not None:
            record.exc_text = safe_traceback(record.exc_info[1])
        if isinstance(record.args, tuple):
            record.args = tuple(_safe_value(a) for a in record.args)
        elif isinstance(record.args, dict):
            record.args = {k: _safe_value(v) for k, v in record.args.items()}
        if isinstance(record.msg, BaseException):
            record.msg = safe_error_text(record.msg)
        return True


SCRUBBED_LOGGERS = (
    "",
    "uvicorn",
    "uvicorn.error",
    "uvicorn.access",
    "celery",
    "celery.app.trace",
    "celery.task",
    "multiprocessing",  # billiard's pool logger: Celery gives it its own handler
)


def install_safe_exception_filter() -> None:
    """Add the filter once to every handler those loggers have now, and to the last resort."""
    handlers = [h for name in SCRUBBED_LOGGERS for h in logging.getLogger(name).handlers]
    if logging.lastResort is not None:
        handlers.append(logging.lastResort)
    for handler in handlers:
        if not any(isinstance(f, SafeExceptionFilter) for f in handler.filters):
            handler.addFilter(SafeExceptionFilter())
