"""The name rule: the one rule a diary with a name starts with.

It looks for the diary's name in an event's title or description, and follows
the name until the owner edits its conditions. Deleted, it never comes back.
"""

from __future__ import annotations

import unicodedata

from sqlalchemy import exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AutoCreationRule, Diary
from app.workers.rules import tidy


def _ends_in_letter(text: str) -> bool:
    """Whether *text* ends with a letter, or with combining marks on a letter (row 77).

    An emoji's variation selector is a mark too, but not on a letter.
    """
    i = len(text) - 1
    while i >= 0 and unicodedata.category(text[i]).startswith("M"):
        i -= 1
    return i >= 0 and text[i].isalpha()


def name_rule_word(subject_name: str | None, subject_relation: str) -> str | None:
    """What the name rule looks for, or None when the name gives nothing usable.

    The whole name for a family, else the first word; it starts with a letter and ends
    with a letter or a combining mark (row 77); at least two characters. Migration 0027
    holds a frozen copy of the version before marks were kept.
    """
    text = tidy(subject_name or "")
    if subject_relation != "family":
        text = text.split(" ", 1)[0]
    start, end = 0, len(text)
    while start < end and not text[start].isalpha():
        start += 1
    while end > start and not _ends_in_letter(text[start:end]):
        end -= 1
    word = text[start:end]
    return word if len(word) >= 2 else None


def _condition(word: str) -> dict:
    return {
        "op": "OR",
        "children": [
            {"field": field, "op": "contains_word", "value": word}
            for field in ("title", "description")
        ],
    }


def _title(word: str) -> str:
    return f"Events that mention {word}"


def _generated_word(condition: dict) -> str | None:
    """The word in a condition this module made, or None for any other condition."""
    children = condition.get("children") or [{}]
    word = children[0].get("value")
    return word if isinstance(word, str) and condition == _condition(word) else None


async def sync_name_rule(db: AsyncSession, diary: Diary, *, enabled: bool = True) -> bool:
    """Make the diary's name rule, or have it follow the diary's name.

    *enabled* is for a rule made now; one that is there stays on or off. Returns True when an
    enabled rule was made or its word changed, other than in its capitals. The caller commits.
    """
    word = name_rule_word(diary.subject_name, diary.subject_relation)
    if word is None:
        return False  # a rule already made keeps its word

    # Row lock, and fresh values: the owner may be saving the rule right now.
    # FOR NO KEY UPDATE: does not wait on rows being inserted that point at the rule.
    rule = (
        await db.execute(
            select(AutoCreationRule)
            .where(AutoCreationRule.diary_id == diary.id, AutoCreationRule.source == "auto_name")
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if rule is None:
        return await _make(db, diary, word, enabled)

    if rule.conditions_edited_at is not None:
        return False
    # An edit saved by the release before this one is not marked, so check the shape too.
    old_word = _generated_word(rule.condition)
    if old_word is None or old_word == word:
        return False

    if rule.name == _title(old_word):
        rule.name = _title(word)
    rule.condition = _condition(word)
    if not rule.enabled or old_word.casefold() == word.casefold():
        return False  # off, or it matches what it did before: matching ignores case
    # The new name chooses its own past events (workers/name_picks.py).
    rule.past_until = rule.past_picks = None
    return True


async def _make(db: AsyncSession, diary: Diary, word: str, enabled: bool) -> bool:
    """Make the rule, once ever, and only for a diary with no rules. True when made on.

    Rules made by "Always add ...?" (services/always_rule.py) don't count.
    """
    claimed = await db.execute(
        update(Diary)
        .where(
            Diary.id == diary.id,
            Diary.name_rule_made_at.is_(None),
            ~exists().where(
                AutoCreationRule.diary_id == Diary.id,
                AutoCreationRule.source != "auto_learned",
            ),
        )
        .values(name_rule_made_at=func.now())
        .returning(Diary.id)
        .execution_options(synchronize_session=False)
    )
    if claimed.scalar_one_or_none() is None:
        return False
    db.add(
        AutoCreationRule(
            diary_id=diary.id,
            name=_title(word),
            enabled=enabled,
            condition=_condition(word),
            options={"recurring": "per_instance", "multi_day": "per_day"},
            source="auto_name",
        )
    )
    await db.flush()
    return enabled
