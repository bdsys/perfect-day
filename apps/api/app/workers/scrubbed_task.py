"""The base class of every Celery task: failures and retries carry safe text (row 78).

Celery turns a task's exception into text itself before it logs the failure or the
retry (`celery/app/trace.py`), so a log filter can't clean it afterwards. Outside dev
and test, the task hands Celery an error whose text is already safe instead.
"""

from __future__ import annotations

from typing import Any

import structlog
from celery import Task
from celery.exceptions import Ignore, Reject, Retry

from app.core.config import get_settings
from app.core.redact import ScrubbedError, safe_error_text, safe_traceback, scrubbing_on

log = structlog.get_logger()


def _scrubbing() -> bool:
    return scrubbing_on(get_settings().env)


class ScrubbedTask(Task):
    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        try:
            return super().__call__(*args, **kwargs)
        except (Retry, Ignore, Reject):
            raise
        except ScrubbedError as exc:
            if not _scrubbing():
                raise
            # Celery raises a retry's `exc` with the original error as its cause, and
            # its traceback text would print that cause: cut the chain.
            raise ScrubbedError(str(exc)) from None
        except Exception as exc:
            if not _scrubbing():
                raise
            log.error("task_failed", task=self.name, exception=safe_traceback(exc))
            raise ScrubbedError(safe_error_text(exc)) from None

    def retry(  # type: ignore[override]
        self,
        args: Any = None,
        kwargs: Any = None,
        exc: Exception | None = None,
        throw: bool = True,
        eta: Any = None,
        countdown: Any = None,
        max_retries: int | None = None,
        **options: Any,
    ) -> Any:
        if exc is not None and not isinstance(exc, ScrubbedError) and _scrubbing():
            exc = ScrubbedError(safe_error_text(exc))
        return super().retry(
            args=args,
            kwargs=kwargs,
            exc=exc,
            throw=throw,
            eta=eta,
            countdown=countdown,
            max_retries=max_retries,
            **options,
        )
