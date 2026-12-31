"""Row 122: comments and reactions never reach the AI (the /ai page promises it)."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import inspect

import app
from app.models import Entry

APP = Path(app.__file__).parent
TALK = (
    "EntryComment",
    "EntryReaction",
    "CommentReaction",
    "entry_comments",
    "entry_reactions",
    "comment_reactions",
    "services.talk",
)


def test_no_code_that_reaches_the_ai_touches_them():
    files = set((APP / "workers").rglob("*.py"))
    files |= {p for p in (APP / "services").glob("*.py") if "app.workers.llm" in p.read_text()}
    assert len(files) > 20
    touching = {
        str(p.relative_to(APP)) for p in files if any(word in p.read_text() for word in TALK)
    }
    assert touching == set()


def test_loading_an_entry_never_loads_them():
    related = {r.mapper.class_.__name__ for r in inspect(Entry).relationships}
    assert related and not related & {"EntryComment", "EntryReaction", "CommentReaction"}
