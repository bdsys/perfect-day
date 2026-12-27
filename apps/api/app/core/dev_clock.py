"""The special days' date for browser tests: a request says which day it is.

Which special days are offered depends on the date, and a test has to pass on any date.
main.py uses this in place of `special_days_now` only when `settings.dev_clock_on`: DEV_CLOCK
is set and ENV is dev or test. Production never reads the header.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import Header
from pydantic import AwareDatetime

# No special day is near it. Without the header nothing is offered, so the other browser
# tests see the same bell and diary page at Christmas as in July.
QUIET_DAY = datetime(2027, 7, 20, 12, tzinfo=UTC)


def dev_special_days_now(x_dev_now: Annotated[AwareDatetime | None, Header()] = None) -> datetime:
    return x_dev_now or QUIET_DAY
