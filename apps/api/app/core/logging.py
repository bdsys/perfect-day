from __future__ import annotations

import logging
from collections.abc import MutableMapping
from typing import Any

import structlog
import structlog.stdlib
from opentelemetry import trace
from structlog.types import Processor

from app.core.redact import (
    PublicTokenAccessFilter,
    PublicTokenArgsFilter,
    install_safe_exception_filter,
    scrub_exceptions,
    scrubbing_on,
)

# httpx logs every request URL at INFO. Google Photos base URLs grant access to
# a photo for an hour and picker session ids sit in request paths, so these
# loggers only speak up at WARNING, in the API and in the worker.
QUIET_HTTP_LOGGERS = ("httpx", "httpcore")


def quiet_http_loggers() -> None:
    for name in QUIET_HTTP_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


def _exceptions_as_text(
    logger: object, method_name: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    for key, value in event_dict.items():
        if isinstance(value, BaseException):
            event_dict[key] = str(value)
    return event_dict


def add_trace_id(
    logger: object, method_name: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    """Row 81: a slow trace in Grafana can be found on the admin panel's Logs page."""
    span = trace.get_current_span()
    if span.is_recording():
        event_dict["trace_id"] = format(span.get_span_context().trace_id, "032x")
    return event_dict


def configure_logging(env: str = "dev") -> None:
    quiet_http_loggers()
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, PublicTokenAccessFilter) for f in access.filters):
        access.addFilter(PublicTokenAccessFilter())
    # slowapi's "limit exceeded" warning names the request path for URL-keyed limiters
    # (the app-wide `limiter` covers /v1/public/ too).
    slowapi_logger = logging.getLogger("slowapi")
    if not any(isinstance(f, PublicTokenArgsFilter) for f in slowapi_logger.filters):
        slowapi_logger.addFilter(PublicTokenArgsFilter())
    processors: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        add_trace_id,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
    ]

    # Outside dev and test, error text that can hold saved data never reaches a log (row 78).
    if scrubbing_on(env):
        processors.append(scrub_exceptions)
        install_safe_exception_filter()
    else:
        # Call sites pass the error itself (`error=e`): show what `str(e)` showed,
        # SQL and parameters included, rather than its shorter repr.
        processors.append(_exceptions_as_text)

    if env == "dev":
        processors.append(structlog.dev.ConsoleRenderer())
    else:
        processors.append(structlog.processors.JSONRenderer())

    structlog.configure(
        processors=processors,
        wrapper_class=structlog.make_filtering_bound_logger(20),  # INFO
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )
