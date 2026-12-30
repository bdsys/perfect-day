from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import ColumnElement, any_, cast
from sqlalchemy.dialects.postgresql import ARRAY, UUID


def among(column: Any, ids: Iterable[uuid.UUID]) -> ColumnElement[bool]:
    """One array, not one parameter for each id: there can be more than a query may have."""
    return column == any_(cast(list(ids), ARRAY(UUID(as_uuid=True))))
