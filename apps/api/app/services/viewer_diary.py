"""A diary as the people it is shared with get it: view-only (Andrew, 2026-12-24) and editors
(Andrew, 2026-12-27).

An allow list, like the one for entries in `viewer_entry.py`: a field that isn't named in this
file never leaves the API for them, so a field added to `DiaryOut` is hidden until someone adds
it here on purpose. `tests/unit/test_viewer_diary.py` fails until that choice is
made for a new field.

Viewers get what their pages show: the diary's name, whose it is, what is new, and that its
owner is deleting their account. Its settings are not for them. An editor whose owner's plan
doesn't allow editors is a viewer (`effective_role`).

Editors get that too, and what their work needs: the time zone (a photo request is for a day
there), the owner's plan (its limits hold for them) and guests' photos waiting for review. The
other settings are the owner's: only the owner sees or changes them.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel

from app.services.guest_photos import GuestPhotosWaitingOut
from app.services.plan_view import OwnerPlanOut
from app.services.profile import PersonOut

if TYPE_CHECKING:
    from app.routers.v1.diaries import DiaryOut


class ViewerDeletionNoticeOut(BaseModel):
    owner_name: str
    deletes_on: datetime
    becomes_yours: bool
    goes_to_name: str | None


class _SharedDiary(BaseModel):
    id: uuid.UUID
    name: str
    owner_name: str
    owner: PersonOut | None
    new_entries: int | None
    new_photos: int | None
    deletion_notice: ViewerDeletionNoticeOut | None


class ViewerDiaryOut(_SharedDiary):
    role: Literal["viewer"]


class EditorDiaryOut(_SharedDiary):
    role: Literal["editor"]
    timezone: str
    plan: OwnerPlanOut | None  # on GET /diaries/{id} only
    guest_photos: GuestPhotosWaitingOut | None


def viewer_diary(diary: DiaryOut) -> ViewerDiaryOut:
    """*diary* with only what a viewer may have."""
    return ViewerDiaryOut.model_validate(diary, from_attributes=True)


def shared_diary(diary: DiaryOut) -> DiaryOut | EditorDiaryOut | ViewerDiaryOut:
    """*diary* as its reader may have it: all of it for the owner only."""
    if diary.role == "owner":
        return diary
    if diary.role == "editor":
        return EditorDiaryOut.model_validate(diary, from_attributes=True)
    return viewer_diary(diary)
