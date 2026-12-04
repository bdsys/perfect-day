"""Plan limits for open photo-share links (tracker row 72)."""

from app.services.tier import PLAN_LIMITS, required_tier


def test_open_photo_shares_per_plan():
    assert [PLAN_LIMITS[t].open_photo_shares for t in ("free", "plus", "family")] == [3, 20, 20]


def test_the_cheapest_plan_for_a_fourth_share_is_plus():
    assert required_tier("photo_share", 4) == "plus"
