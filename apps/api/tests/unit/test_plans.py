"""Plan limits and the tier_limit error shape."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi import HTTPException

from app.services.tier import (
    PLAN_LIMITS,
    PLAN_NAMES,
    PlanLimits,
    ensure_backfill_allowed,
    limits_for,
    required_tier,
    tier_limit_error,
)


def test_limits_per_plan() -> None:
    # Photo storage is compared with itself: its numbers are written in PLAN_LIMITS only.
    free, plus, family = (PLAN_LIMITS[t].storage_bytes for t in ("free", "plus", "family"))
    assert limits_for("free") == PlanLimits(1, 5, 1, False, 90, 3, False, 1, 1, 3, free, 3, False)
    assert limits_for("plus") == PlanLimits(
        2, None, None, True, None, 10, False, None, 5, 20, plus, 5, True
    )
    assert limits_for("family") == PlanLimits(
        4, None, None, True, None, None, True, None, 10, 20, family, 5, True
    )


def test_unknown_tier_is_free() -> None:
    assert limits_for("tier1") == limits_for("free")


def test_plan_names() -> None:
    assert PLAN_NAMES == {"free": "Free", "plus": "Plus", "family": "Family"}


def test_required_tier() -> None:
    assert required_tier("diary", 2) == "plus"
    assert required_tier("diary", 3) == "family"
    assert required_tier("diary", 9) == "family"
    assert required_tier("diary_read_only", 2) == "plus"
    assert required_tier("ai_draft", 6) == "plus"
    assert required_tier("photo", 2) == "plus"


def test_required_tier_party() -> None:
    assert required_tier("party", 2) == "plus"


def test_tier_limit_error_shape() -> None:
    exc = tier_limit_error(
        source="ai_draft", limit=5, current=5, needed=6, resets_on=date(2026, 12, 1)
    )
    assert exc.status_code == 403
    assert exc.detail == {
        "code": "tier_limit",
        "details": {
            "limit": 5,
            "current": 5,
            "source": "ai_draft",
            "required_tier": "plus",
            "resets_on": "2026-12-01",
        },
    }


def test_tier_limit_error_without_reset() -> None:
    exc = tier_limit_error(source="diary", limit=1, current=1, needed=2)
    assert "resets_on" not in exc.detail["details"]


def test_required_tier_backfill() -> None:
    assert required_tier("backfill", 91) == "plus"


def test_backfill_allowed() -> None:
    ensure_backfill_allowed("plus", None)
    ensure_backfill_allowed("free", 90)

    with pytest.raises(HTTPException) as exc:
        ensure_backfill_allowed("free", None)
    assert exc.value.detail == {
        "code": "tier_limit",
        "details": {"limit": 90, "current": 0, "source": "backfill", "required_tier": "plus"},
    }

    with pytest.raises(HTTPException) as exc:
        ensure_backfill_allowed("free", 365)
    assert exc.value.detail["details"]["current"] == 365

    with pytest.raises(HTTPException):
        ensure_backfill_allowed("tier1", 91)  # unknown tier is free


def test_people_limits() -> None:
    assert limits_for("free").people_per_diary == 3
    assert limits_for("plus").people_per_diary == 10
    assert limits_for("family").people_per_diary is None
    assert [limits_for(t).editors for t in ("free", "plus", "family")] == [False, False, True]
    assert required_tier("people", 4) == "plus"
    assert required_tier("people", 11) == "family"
    assert required_tier("editor", 1) == "family"
