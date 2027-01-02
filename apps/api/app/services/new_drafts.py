"""Drafts that are new for a person: the one rule behind "Draft (3)" on a diary's page
(row 100) and "3 new drafts to look at" in the bell (row 128).

New = a live draft they didn't make by hand where, since they last opened the diary's Draft
list, the AI finished writing it (unless they asked for that rewrite) or someone else made
it. Never opened the list: everything counts. A draft the AI is still working on, or about
to, is left out until that is done. So is a draft whose rule says "Keep as draft" (row 169).

This says what is new, not who may know: callers check that the person may see drafts.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import ColumnElement, Select, and_, case, exists, func, select

from app.models import (
    AiDraftJob,
    AutoCreationRule,
    Diary,
    DiaryDraftView,
    Entry,
    EntryRuleMatch,
    LLMGeneration,
)

_NEVER = datetime(1970, 1, 1, tzinfo=UTC)


def _news_at(user_id: uuid.UUID) -> ColumnElement[datetime]:
    """When a draft last became news to the person; NULL if it never did."""
    written_at = (
        select(func.max(LLMGeneration.created_at))
        .where(LLMGeneration.entry_id == Entry.id, LLMGeneration.status == "success")
        .correlate(Entry)
        .scalar_subquery()
    )
    # GREATEST skips NULLs, and CASE without ELSE is NULL.
    return func.greatest(
        # A rewrite they asked for themselves (Regenerate) isn't news to them.
        case((Entry.ai_requested_by_user_id.is_distinct_from(user_id), written_at)),
        # Someone else's: their own are left out altogether, below.
        case((Entry.created_by_user_id.is_not(None), Entry.created_at)),
    )


def _kept_by_a_rule() -> ColumnElement[bool]:
    """`self_share.rules_say(entry) == KEEP`, as SQL."""
    return and_(
        Entry.creation_source == "rule",
        exists().where(
            EntryRuleMatch.entry_id == Entry.id,
            AutoCreationRule.id == EntryRuleMatch.rule_id,
            AutoCreationRule.enabled,
            AutoCreationRule.options["sharing"].astext == "draft",
        ),
    )


def new_drafts(user_id: uuid.UUID, *which: ColumnElement[bool]) -> Select:
    """A select of (diary id, diary name, how many drafts are new, when the newest became
    news), one row per diary that has any, for the diaries matching *which*."""
    news_at = _news_at(user_id)
    return (
        select(
            Diary.id.label("diary_id"),
            Diary.name.label("diary_name"),
            func.count().label("drafts"),
            func.max(news_at).label("at"),
        )
        .select_from(Entry)
        .join(Diary, Diary.id == Entry.diary_id)
        .outerjoin(
            DiaryDraftView,
            and_(DiaryDraftView.diary_id == Diary.id, DiaryDraftView.user_id == user_id),
        )
        .where(
            *which,
            Diary.deleted_at.is_(None),
            Entry.status == "draft",
            Entry.deleted_at.is_(None),
            Entry.created_by_user_id.is_distinct_from(user_id),
            ~exists().where(AiDraftJob.entry_id == Entry.id),
            ~_kept_by_a_rule(),
            news_at > func.coalesce(DiaryDraftView.seen_at, _NEVER),
        )
        .group_by(Diary.id, Diary.name)
    )
