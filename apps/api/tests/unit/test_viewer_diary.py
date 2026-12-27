"""A new field on a diary is a choice: is it for people with view-only access too?

They get only what services/viewer_diary.py names (Andrew, 2026-12-24), so a new field is
hidden from them until it is added there. These tests fail until it is on one of the lists.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

import pytest
from pydantic import BaseModel, TypeAdapter

from app.routers.v1.diaries import DeletionNoticeOut, DiaryOut, PeopleOut
from app.services.profile import AvatarInitial, PersonOut
from app.services.viewer_diary import ViewerDeletionNoticeOut, ViewerDiaryOut, viewer_diary

# Owner and editors only. Adding a field here is saying: viewers don't get this.
NOT_FOR_VIEWERS = {
    DiaryOut: {
        # The diary's settings.
        "slug", "timezone", "subject_name", "subject_relation", "birth_date", "voice_override",
        "tone_hint", "scan_enabled", "scan_interval_minutes", "lat", "lon", "location_name",
        # Its history. The trash is the owner's.
        "created_at", "deleted_at", "hard_delete_after",
        # The owner's plan, and what waits for the owner or an editor.
        "plan", "people", "new_comments", "new_reactions", "guest_photos",
    },
    DeletionNoticeOut: set(),
}  # fmt: skip


@pytest.mark.parametrize(
    ("full", "viewers"),
    [(DiaryOut, ViewerDiaryOut), (DeletionNoticeOut, ViewerDeletionNoticeOut)],
)
def test_every_field_is_either_for_viewers_or_not(full: type[BaseModel], viewers: type[BaseModel]):
    fields, shown, hidden = set(full.model_fields), set(viewers.model_fields), NOT_FOR_VIEWERS[full]
    assert shown & hidden == set()
    assert fields == shown | hidden, (
        f"Decide whether viewers get this field of {full.__name__}: add it to "
        f"{viewers.__name__} in services/viewer_diary.py, or to NOT_FOR_VIEWERS here."
    )


def test_what_a_viewer_is_told_about_the_owner_is_only_this():
    assert set(PersonOut.model_fields) == {"id", "name", "avatar"}


def _diary() -> DiaryOut:
    now = datetime(2026, 5, 16, 16, 7, tzinfo=UTC)
    some_id = uuid.uuid4()
    return DiaryOut(
        id=some_id, name="Our days", slug="zorb-slug", timezone="America/Zorb",
        subject_name="Kettle", subject_relation="child", birth_date=date(2023, 3, 14),
        voice_override="third", tone_hint="zorbing", scan_enabled=True, scan_interval_minutes=4321,
        lat=47.5, lon=-122.5, location_name="Everett", deleted_at=None, hard_delete_after=None,
        created_at=now, role="viewer", owner_name="Sam",
        owner=PersonOut(id=some_id, name="Sam", avatar=AvatarInitial(kind="initial")),
        new_entries=2, new_photos=3, people=PeopleOut(used=1, limit=3),
        deletion_notice=DeletionNoticeOut(owner_name="Sam", deletes_on=now, becomes_yours=True),
    )  # fmt: skip


def test_a_viewer_gets_the_short_form_through_the_endpoints_own_response_model():
    """The endpoints answer with either shape: the right one must come out."""
    either = TypeAdapter(DiaryOut | ViewerDiaryOut)
    full = _diary()

    sent = either.dump_python(either.validate_python(viewer_diary(full)), mode="json")
    kept = either.dump_python(either.validate_python(full), mode="json")

    assert set(sent) == set(ViewerDiaryOut.model_fields)
    assert (sent["name"], sent["owner"]["name"]) == ("Our days", "Sam")
    assert (sent["new_entries"], sent["new_photos"]) == (2, 3)
    assert sent["deletion_notice"]["becomes_yours"] is True
    assert set(kept) == set(DiaryOut.model_fields)


def test_only_a_viewers_diary_is_made_short():
    """Anyone else would lose what their pages need."""
    with pytest.raises(ValueError, match="role"):
        viewer_diary(_diary().model_copy(update={"role": "editor"}))
