"""Just for us: who may know that an entry exists, and who can't."""

from __future__ import annotations

import pytest

from app.services.entry_access import can_see, is_finished, may_edit

EVERY_STATUS = {"draft", "published", "just_us"}


@pytest.mark.parametrize("role", [None, "editor"])
def test_the_owner_and_an_acting_editor_see_everything(role):
    assert may_edit(role)
    assert {s for s in EVERY_STATUS if can_see(role, s)} == EVERY_STATUS


@pytest.mark.parametrize("role", ["viewer", "", "guest"])
def test_anyone_else_sees_published_entries_and_nothing_more(role):
    assert not may_edit(role)
    assert {s for s in EVERY_STATUS | {"a status added later"} if can_see(role, s)} == {"published"}


def test_only_a_draft_is_unfinished():
    assert {s for s in EVERY_STATUS if is_finished(s)} == {"published", "just_us"}


def test_the_database_allows_exactly_these():
    from app.models import Entry

    check = next(c for c in Entry.__table__.constraints if c.name == "ck_entries_status")
    assert str(check.sqltext) == "status IN ('draft','published','just_us')"
