"""party_questions, party_question_choices, party_poll_answers

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-02
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def _fk(name: str, target: str, nullable: bool = False) -> sa.Column:
    return sa.Column(
        name,
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey(target, ondelete="CASCADE"),
        nullable=nullable,
    )


def upgrade() -> None:
    op.create_table(
        "party_questions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        _fk("party_id", "parties.id"),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("prompt", sa.String(200), nullable=False),
        sa.Column("kind", sa.String(4), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("kind IN ('one','many','text')", name="ck_party_questions_kind"),
    )
    op.create_index("ix_party_questions_party_id", "party_questions", ["party_id"])

    op.create_table(
        "party_question_choices",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        _fk("question_id", "party_questions.id"),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("label", sa.String(100), nullable=False),
    )
    op.create_index(
        "ix_party_question_choices_question_id", "party_question_choices", ["question_id"]
    )

    op.create_table(
        "party_poll_answers",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        _fk("rsvp_id", "party_rsvps.id"),
        _fk("question_id", "party_questions.id"),
        _fk("choice_id", "party_question_choices.id", nullable=True),
        sa.Column("text", sa.String(500), nullable=True),
        sa.CheckConstraint(
            "(choice_id IS NULL) <> (text IS NULL)", name="ck_party_poll_answers_one"
        ),
    )
    op.create_index(
        "uq_party_poll_answers_choice",
        "party_poll_answers",
        ["rsvp_id", "choice_id"],
        unique=True,
        postgresql_where=sa.text("choice_id IS NOT NULL"),
    )
    op.create_index(
        "uq_party_poll_answers_text",
        "party_poll_answers",
        ["rsvp_id", "question_id"],
        unique=True,
        postgresql_where=sa.text("text IS NOT NULL"),
    )
    op.create_index("ix_party_poll_answers_rsvp_id", "party_poll_answers", ["rsvp_id"])
    op.create_index("ix_party_poll_answers_question_id", "party_poll_answers", ["question_id"])


def downgrade() -> None:
    op.drop_table("party_poll_answers")
    op.drop_table("party_question_choices")
    op.drop_table("party_questions")
