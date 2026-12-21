"""Sign out everywhere at once: a session version on each account.

users.session_version (integer, default 0) is stamped into every access token as "sv".
A password reset, a Google sign-in that claims an unconfirmed account, and "Sign out of
all devices" raise it, so access tokens handed out before stop working at once instead
of up to 15 minutes later. Tokens issued before this release carry no "sv" and count as
0, so the deploy signs nobody out. The previous release ignores the column, so rolling
the app back needs no downgrade.

Revision ID: 0048
Revises: 0047
Create Date: 2026-12-21
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("session_version", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("users", "session_version")
