"""A diary as someone with view-only access gets it (Andrew, 2026-12-24).

An allow list, like the one for entries in `viewer_entry.py`: a field that isn't named in this
file never leaves the API for a viewer, so a field added to `DiaryOut` is hidden from them until
someone adds it here on purpose. `tests/unit/test_viewer_diary.py` fails until that choice is
made for a new field.

Viewers get what their pages show: the diary's name, whose it is, what is new, and that its
owner is deleting their account. Its settings are not for them. An editor whose owner's plan
doesn't allow editors is a viewer (`effective_role`).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel

from app.services.profile import PersonOut

if TYPE_CHECKING:
    from app.routers.v1.diaries import DiaryOut


class ViewerDeletionNoticeOut(BaseModel):
    owner_name: str
    deletes_on: datetime
    becomes_yours: bool
    goes_to_name: str | None


class ViewerDiaryOut(BaseModel):
    id: uuid.UUID
    name: str
    role: Literal["viewer"]
    owner_name: str
    owner: PersonOut | None
    new_entries: int | None
    new_photos: int | None
    deletion_notice: ViewerDeletionNoticeOut | None


def viewer_diary(diary: DiaryOut) -> ViewerDiaryOut:
    """*diary* with only what a viewer may have."""
    return ViewerDiaryOut.model_validate(diary, from_attributes=True)
