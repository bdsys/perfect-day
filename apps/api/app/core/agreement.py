"""Which changes to the terms, the privacy policy or the AI agreement ask everyone again
(tracker row 133).

`CHANGES` is written by hand, in the release that ships the change. Add one only when it
matters to families: a new company receiving their data, new rules, something new sent to
the AI. Fixing a typo adds nothing here, and neither does moving a page's "Last changed"
date (`AI_TERMS_VERSION`, `PRIVACY_VERSION`, `TERMS_VERSION`).

To ask again, add a line at the end with the next number, one plain sentence people will
read ("What's new since you last agreed"), and whether it is about what the AI is sent.
Never renumber or remove a line: accounts store the number they accepted.

Until someone accepts, the app shows them only the agreement and the API refuses the rest
(`app/core/auth.py`), but their diaries carry on: scans and drafts go on under the terms
they accepted. With `about_ai`, nothing of a diary goes to the AI until its *owner* has
accepted, as before the first agreement (row 112), whoever else is in the diary.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.models import User


@dataclass(frozen=True)
class Change:
    version: int
    text: str
    about_ai: bool


CHANGES: tuple[Change, ...] = (
    Change(
        version=1,
        text="Perfect Day now has terms of service and a privacy policy.",
        about_ai=False,
    ),
)

# From this `ai_agreement_version` on, the agreement's one box covered the terms and the
# privacy policy too, which is change 1 (app/core/ai_agreement.py).
ALL_THREE_FROM = "2026-12-23"
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")

# What an agreement screen from before this list, which sends no number, showed.
BEFORE_NUMBERS = 1


def latest_version() -> int:
    """What agreeing now accepts."""
    return max((c.version for c in CHANGES), default=0)


def accepted_version(user: User) -> int:
    """The newest change the account accepted; 0 for none.

    `agreed_change` is empty for accounts that agreed before it existed, or while an older
    release was running: then the version they agreed to says which. One that can't be read
    counts as not accepted, so the worst case is one more question.
    """
    if user.ai_agreed_at is None:
        return 0
    if user.agreed_change is not None:
        return user.agreed_change
    version = user.ai_agreement_version or ""
    return 1 if _DATE.fullmatch(version) and version >= ALL_THREE_FROM else 0


def missed_changes(user: User) -> list[Change]:
    """What changed since the account last agreed, oldest first. Empty for an account that
    never agreed to anything: all of it is new to them."""
    if user.ai_agreed_at is None:
        return []
    accepted = accepted_version(user)
    return sorted((c for c in CHANGES if c.version > accepted), key=lambda c: c.version)


def must_agree(user: User) -> bool:
    """Reads only the account's own row, which every request has loaded."""
    return user.ai_agreed_at is None or bool(missed_changes(user))


def ai_allowed(owner: User) -> bool:
    """Whether anything of this owner's diaries may go to the AI."""
    return owner.ai_agreed_at is not None and not any(c.about_ai for c in missed_changes(owner))
