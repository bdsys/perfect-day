"""What somebody ticked on the page."""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field


class Choices(BaseModel):
    diary_ids: list[uuid.UUID] = Field(default=[], max_length=200)  # not theirs: ignored
    other_photos: bool = True  # on no entry of a diary of theirs
    account: bool = True
    drafts: bool = True  # and "Just for us"
    as_json: bool = True
    as_csv: bool = False
