"""Entries that share themselves, set per rule (row 169).

A rule says what happens to the entries it makes: "draft" (keep as draft, no notices), "ask"
(today's way, and what every rule starts with) or "auto" (share automatically, 24 hours after
a photo is added).

The design: docs/superpowers/specs/2027-01-01-self-sharing-entries-design.md.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from app.models import AutoCreationRule

Sharing = Literal["draft", "ask", "auto"]
ASK: Sharing = "ask"
AUTO: Sharing = "auto"


def with_sharing(options: dict, sharing: Sharing, now: datetime) -> dict:
    """A rule's options with *sharing* in them. Setting "auto" again keeps the time it became
    that: only entries made since may share themselves."""
    if sharing == AUTO and options.get("sharing") == AUTO:
        return options
    rest = {k: v for k, v in options.items() if k not in AutoCreationRule.SHARING_KEYS}
    rest["sharing"] = sharing
    if sharing == AUTO:
        rest["sharing_since"] = now.isoformat()
    return rest
