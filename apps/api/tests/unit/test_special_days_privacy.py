"""Row 140: which special days a family keeps can hint at its religion. It stays out of the
AI, emails, phone notices and the admin panel, and only browser tests choose the date."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import app
from app.core.config import Settings
from app.core.dev_clock import QUIET_DAY
from app.services.special_day_list import occasions_on

APP = Path(app.__file__).parent
WORDS = ("special_day", "SpecialDay", "special-day")


def test_no_ai_email_phone_or_admin_code_touches_them():
    files = {p for d in ("workers", "admin", "services/email") for p in (APP / d).rglob("*.py")}
    files |= {p for p in (APP / "services").glob("*.py") if "app.workers.llm" in p.read_text()}
    files |= {APP / "services" / f"{n}.py" for n in ("admin_ops", "entry_notices", "web_push")}
    assert len(files) > 40 and all(p.exists() for p in files)
    touching = {str(p.relative_to(APP)) for p in files if any(w in p.read_text() for w in WORDS)}
    assert touching == set()


def test_the_code_that_handles_them_logs_nothing():
    files = [*APP.rglob("special_day*.py"), APP / "core" / "dev_clock.py"]
    assert len(files) == 6
    for path in files:
        text = path.read_text()
        assert "import logging" not in text and "structlog" not in text, path


@pytest.mark.parametrize(
    ("values", "on"),
    [
        ({"env": "test", "dev_clock": True}, True),
        ({"env": "dev", "dev_clock": True}, True),
        ({"env": "test"}, False),
        ({"env": "production", "dev_clock": True}, False),
        ({"env": "dev", "dev_clock": True, "resend_api_key": "k"}, False),
    ],
)
def test_only_a_test_stack_can_choose_the_date(values, on):
    settings = Settings(_env_file=None, **{"dev_clock": False, "resend_api_key": "", **values})
    assert settings.dev_clock_on is on


def test_nothing_is_offered_near_the_quiet_day():
    for hours in (-24, 0, 24):
        assert occasions_on((QUIET_DAY + timedelta(hours=hours)).date()) == []
    assert QUIET_DAY > datetime(2027, 1, 1, tzinfo=UTC)
