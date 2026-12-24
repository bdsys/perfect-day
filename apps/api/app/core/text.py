"""Text the database can store, for everything people type (request bodies)."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, model_validator

# Postgres can't store a null character, in text or in JSON. Half an emoji (a lone
# surrogate: what is left when a phone or a script cuts text in the middle of one) can't be
# written as UTF-8 at all.
_UNSTORABLE = re.compile("[\x00\ud800-\udfff]")
_MAX_DEPTH = 50  # no request nests this deep; what does is dropped, never followed


def storable(value: Any, _depth: int = 0) -> Any:
    """*value* without the characters the database can't store: text, or JSON holding text
    at any depth. They are never visible, so dropping them beats refusing what was typed."""
    if isinstance(value, str):
        return _UNSTORABLE.sub("", value)
    if isinstance(value, dict | list | tuple) and _depth >= _MAX_DEPTH:
        return None
    if isinstance(value, dict):
        return {storable(k): storable(v, _depth + 1) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [storable(v, _depth + 1) for v in value]
    return value


class InputModel(BaseModel):
    """Base of every request body that carries text: cleaned before its own rules run, so a
    length or "not empty" rule sees what will be stored. A test checks every route's body."""

    @model_validator(mode="before")
    @classmethod
    def _drop_unstorable(cls, data: Any) -> Any:
        return storable(data)
