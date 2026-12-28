"""A new field on a diary is a choice: is it for the people it is shared with too?

They get only what services/viewer_diary.py names (view-only: Andrew, 2026-12-24; editors:
Andrew, 2026-12-27), so a new field is hidden from them until it is added there.
These tests fail until it is on one of the lists.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

import pytest
from pydantic import BaseModel, TypeAdapter

from app.routers.v1.diaries import DeletionNoticeOut, DiaryOut, PeopleOut
from app.services.profile import AvatarInitial, PersonOut
from app.services.viewer_diary import (
    EditorDiaryOut,
    ViewerDeletionNoticeOut,
    ViewerDiaryOut,
    shared_diary,
    viewer_diary,
)

# What an editor's work needs, on top of what viewers get.
FOR_EDITORS = {"timezone", "plan", "guest_photos"}

# Adding a field here is saying: viewers don't get this. Only FOR_EDITORS goes to editors.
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


def test_an_editor_gets_what_viewers_get_and_three_more():
    assert set(EditorDiaryOut.model_fields) == set(ViewerDiaryOut.model_fields) | FOR_EDITORS
    assert FOR_EDITORS <= NOT_FOR_VIEWERS[DiaryOut]


def test_what_a_viewer_is_told_about_the_owner_is_only_this():
    assert set(PersonOut.model_fields) == {"id", "name", "avatar"}


def _diary(role: str = "viewer") -> DiaryOut:
    now = datetime(2026, 5, 16, 16, 7, tzinfo=UTC)
    some_id = uuid.uuid4()
    return DiaryOut(
        id=some_id, name="Our days", slug="zorb-slug", timezone="America/Zorb",
        subject_name="Kettle", subject_relation="child", birth_date=date(2023, 3, 14),
        voice_override="third", tone_hint="zorbing", scan_enabled=True, scan_interval_minutes=4321,
        lat=47.5, lon=-122.5, location_name="Everett", deleted_at=None, hard_delete_after=None,
        created_at=now, role=role, owner_name="Sam",
        owner=PersonOut(id=some_id, name="Sam", avatar=AvatarInitial(kind="initial")),
        new_entries=2, new_photos=3, people=PeopleOut(used=1, limit=3),
        deletion_notice=DeletionNoticeOut(owner_name="Sam", deletes_on=now, becomes_yours=True),
    )  # fmt: skip


@pytest.mark.parametrize(
    ("role", "shape"), [("viewer", ViewerDiaryOut), ("editor", EditorDiaryOut), ("owner", DiaryOut)]
)
def test_each_reader_gets_their_form_through_the_endpoints_own_response_model(role, shape):
    """The endpoints answer with any of the three shapes: the right one must come out."""
    any_form = TypeAdapter(DiaryOut | EditorDiaryOut | ViewerDiaryOut)

    sent = any_form.dump_python(any_form.validate_python(shared_diary(_diary(role))), mode="json")

    assert set(sent) == set(shape.model_fields)
    assert sent["role"] == role
    assert (sent["name"], sent["owner"]["name"]) == ("Our days", "Sam")
    assert (sent["new_entries"], sent["new_photos"]) == (2, 3)
    assert sent["deletion_notice"]["becomes_yours"] is True


def test_only_a_viewers_diary_is_made_short():
    """Anyone else would lose what their pages need."""
    with pytest.raises(ValueError, match="role"):
        viewer_diary(_diary().model_copy(update={"role": "editor"}))
