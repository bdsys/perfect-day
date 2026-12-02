"""Where a rule came from, and a name rule for diaries that have a name.

Adds auto_creation_rules.source and conditions_edited_at, and diaries.name_rule_made_at.
Makes the name rule for existing diaries that are not deleted, have a usable name and have
no rules. The previous release keeps working: source has a server default, the other two
columns are nullable.

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-02
"""

from __future__ import annotations

import json
import unicodedata
import uuid

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def _word(subject_name: str | None, subject_relation: str) -> str | None:
    """A frozen copy of the app's name-rule word, so this migration never changes with it.

    The whole name for a family, else the first word; letters only at its ends; at least
    two characters.
    """
    text = " ".join(unicodedata.normalize("NFC", subject_name or "").split())
    if subject_relation != "family":
        text = text.split(" ", 1)[0]
    start, end = 0, len(text)
    while start < end and not text[start].isalpha():
        start += 1
    while end > start and not text[end - 1].isalpha():
        end -= 1
    word = text[start:end]
    return word if len(word) >= 2 else None


def upgrade() -> None:
    op.add_column(
        "auto_creation_rules",
        sa.Column("source", sa.String(20), nullable=False, server_default="user"),
    )
    op.add_column(
        "auto_creation_rules",
        sa.Column("conditions_edited_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "diaries", sa.Column("name_rule_made_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_check_constraint(
        "ck_auto_creation_rules_source",
        "auto_creation_rules",
        "source IN ('user','auto_name','auto_learned','ai')",
    )
    op.create_index(
        "uq_auto_creation_rules_name_rule",
        "auto_creation_rules",
        ["diary_id"],
        unique=True,
        postgresql_where=sa.text("source = 'auto_name'"),
    )

    conn = op.get_bind()
    # Any diary with a rule, deleted or not, has had its chance: the name rule is not made later.
    conn.execute(
        sa.text(
            "UPDATE diaries SET name_rule_made_at = now() "
            "WHERE EXISTS (SELECT 1 FROM auto_creation_rules r WHERE r.diary_id = diaries.id)"
        )
    )
    candidates = conn.execute(
        sa.text(
            "SELECT id, subject_name, subject_relation FROM diaries "
            "WHERE deleted_at IS NULL AND name_rule_made_at IS NULL AND subject_name IS NOT NULL"
        )
    ).all()
    for diary_id, subject_name, subject_relation in candidates:
        word = _word(subject_name, subject_relation)
        if word is None:
            continue
        condition = {
            "op": "OR",
            "children": [
                {"field": field, "op": "contains_word", "value": word}
                for field in ("title", "description")
            ],
        }
        conn.execute(
            sa.text(
                "INSERT INTO auto_creation_rules "
                "(id, diary_id, name, enabled, condition, options, source) "
                "VALUES (:id, :d, :n, true, CAST(:c AS jsonb), CAST(:o AS jsonb), 'auto_name')"
            ),
            {
                "id": uuid.uuid4(),
                "d": diary_id,
                "n": f"Events that mention {word}",
                "c": json.dumps(condition),
                "o": json.dumps({"recurring": "per_instance", "multi_day": "per_day"}),
            },
        )
        conn.execute(
            sa.text("UPDATE diaries SET name_rule_made_at = now() WHERE id = :d"), {"d": diary_id}
        )


def downgrade() -> None:
    op.execute("DELETE FROM auto_creation_rules WHERE source = 'auto_name'")
    op.drop_index("uq_auto_creation_rules_name_rule", table_name="auto_creation_rules")
    op.drop_constraint("ck_auto_creation_rules_source", "auto_creation_rules", type_="check")
    op.drop_column("diaries", "name_rule_made_at")
    op.drop_column("auto_creation_rules", "conditions_edited_at")
    op.drop_column("auto_creation_rules", "source")
