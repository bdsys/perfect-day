"""The photo storage limit of each plan, and its refusal."""

from app.services.tier import PLAN_LIMITS, tier_limit_error


def test_every_plan_has_a_limit_and_a_bigger_plan_has_more_room():
    limits = [plan.storage_bytes for plan in PLAN_LIMITS.values()]
    assert limits[0] > 0
    assert limits == sorted(set(limits))


def test_the_refusal_names_the_cheapest_plan_with_room():
    free = PLAN_LIMITS["free"].storage_bytes
    error = tier_limit_error(source="storage", limit=free, current=free, needed=free + 1)
    assert error.status_code == 403
    assert error.detail == {
        "code": "tier_limit",
        "details": {"limit": free, "current": free, "source": "storage", "required_tier": "plus"},
    }
