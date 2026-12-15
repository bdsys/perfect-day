"""Row 109: ai_calls, one row per call to an AI provider with what it cost (admin only).

Copies the existing llm_generations rows in as estimates: one row per draft run (retries
were not recorded), priced from input and output tokens without cache tokens (not recorded
either), at the prices of 2026-12-15 frozen here so this migration never changes with the
app's price table. Only Claude Opus 5.5 had been used in production. A new table the
previous release never reads: safe to roll back past.

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-15
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_calls",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("purpose", sa.String(length=20), nullable=False),
        sa.Column("mode", sa.String(length=10), nullable=True),
        sa.Column("provider", sa.String(length=20), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("outcome", sa.String(length=10), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("cache_write_tokens", sa.Integer(), nullable=True),
        sa.Column("cache_read_tokens", sa.Integer(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column("estimated", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column(
            "diary_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("diaries.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.CheckConstraint("purpose IN ('draft','rule_suggestions')", name="ck_ai_calls_purpose"),
        sa.CheckConstraint(
            "outcome IN ('answered','unusable','error','abandoned')", name="ck_ai_calls_outcome"
        ),
    )
    op.create_index("ix_ai_calls_created_at", "ai_calls", ["created_at"])
    op.create_index("ix_ai_calls_diary_id", "ai_calls", ["diary_id"])
    op.execute(
        """
        INSERT INTO ai_calls (
            id, created_at, purpose, mode, provider, model, outcome,
            input_tokens, output_tokens, cost_usd, estimated, latency_ms, diary_id
        )
        SELECT
            gen_random_uuid(), g.created_at, 'draft', g.mode,
            CASE
                WHEN g.model LIKE 'gateway:%' THEN 'gateway'
                WHEN g.model LIKE 'claude-%' THEN 'anthropic'
                WHEN g.model LIKE 'gemini-%' THEN 'gemini'
                ELSE 'unknown'
            END,
            g.model,
            CASE
                WHEN g.input_tokens IS NULL AND g.output_tokens IS NULL THEN 'error'
                ELSE 'answered'
            END,
            g.input_tokens, g.output_tokens,
            CASE
                WHEN g.input_tokens IS NULL AND g.output_tokens IS NULL THEN 0
                WHEN g.model LIKE 'gateway:%' THEN 0
                WHEN g.model ~ '^claude-opus-5-5(-[0-9]+)?$' THEN round(
                    (coalesce(g.input_tokens, 0) * 4 + coalesce(g.output_tokens, 0) * 20)
                    / 1000000.0, 6)
                ELSE NULL
            END,
            true, g.latency_ms, e.diary_id
        FROM llm_generations g
        JOIN entries e ON e.id = g.entry_id
        """
    )


def downgrade() -> None:
    op.drop_index("ix_ai_calls_diary_id", table_name="ai_calls")
    op.drop_index("ix_ai_calls_created_at", table_name="ai_calls")
    op.drop_table("ai_calls")
