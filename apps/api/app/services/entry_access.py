"""Who may know that an entry exists: the one rule for every read.

    draft, just_us   the diary's owner, and editors who can edit now
    published        everyone in the diary, and a friend tagged in it (row 148)

Anyone else must not be able to tell that an entry they can't see exists: not from a list, a
count, a notice, an email, a photo, or a 403 where a missing entry gives a 404.

"Just for us" is a status, not a mark on a published entry, so code that asks for
`status == "published"` hides a private entry rather than showing it.
tests/unit/test_entry_reads_go_through_the_rule.py fails when new code reads entries without
this module, tests/integration/test_just_us_leaves_no_trace.py when an endpoint gives one away.
"""

from __future__ import annotations

import uuid

from sqlalchemy import ColumnElement, and_, exists, or_, true
from sqlalchemy.orm import InstrumentedAttribute, aliased

from app.models import Diary, Entry, EntryTag, User
from app.services.sharing import may_edit_diary

PUBLISHED = "published"
JUST_US = "just_us"
# Not a draft any more: the parent signed it off. It can be reacted to and commented on, and
# the AI never writes over it.
FINISHED = (PUBLISHED, JUST_US)


def may_edit(role: str | None) -> bool:
    """*role* is what `_get_diary_or_404` returned: None for the owner, else the role the
    person has right now. An unknown role sees least."""
    return role is None or role == "editor"


def can_see(role: str | None, status: str) -> bool:
    """May someone with *role* in the diary know about an entry with this status?"""
    return status == PUBLISHED or may_edit(role)


def is_finished(status: str) -> bool:
    return status in FINISHED


def seen_by(role: str | None) -> ColumnElement[bool]:
    """`can_see` as SQL, for a query within one diary."""
    return true() if may_edit(role) else Entry.status == PUBLISHED


def seen_by_member(
    user_id: uuid.UUID | ColumnElement[uuid.UUID] | InstrumentedAttribute[uuid.UUID],
) -> ColumnElement[bool]:
    """`can_see` as SQL, for a query over many diaries joined to Diary. It doesn't check that
    the person is in the diary: the query around it does."""
    return or_(Entry.status == PUBLISHED, may_edit_diary(user_id))


def tagged_in(
    user_id: uuid.UUID | ColumnElement[uuid.UUID] | InstrumentedAttribute[uuid.UUID],
) -> ColumnElement[bool]:
    """For a query with Entry: a tag opens it to this person (row 148). Only this entry, only
    while it is for everyone in the diary, and whether or not they are in the diary. The query
    around it leaves out an entry or a diary in the trash."""
    diary, owner = aliased(Diary), aliased(User)
    return and_(
        Entry.status == PUBLISHED,
        # Everything outside belongs to the query around this: *user_id* may be a column of it.
        exists()
        .where(EntryTag.entry_id == Entry.id, EntryTag.user_id == user_id)
        .correlate_except(EntryTag),
        # Someone deleting their account shows a diary's entries to nobody new meanwhile.
        exists()
        .where(
            diary.id == Entry.diary_id, owner.id == diary.owner_user_id, owner.deleted_at.is_(None)
        )
        .correlate_except(diary, owner),
    )


def finished_for(user_id: uuid.UUID) -> ColumnElement[bool]:
    """Like `seen_by_member`, without drafts: what can be read, reacted to and announced."""
    return and_(Entry.status.in_(FINISHED), seen_by_member(user_id))
