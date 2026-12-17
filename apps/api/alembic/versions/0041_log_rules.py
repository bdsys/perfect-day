"""Row 117: log rules, lines the admin chose not to count or not to keep.

Seeds the starting rules found on the NUC on 2026-12-17: the firewall's lines and two
other programs' AppArmor denials (not kept), and Docker's routine container-teardown
errors (kept, not counted). The previous release ignores the table, so rolling the app
back needs no downgrade.

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-17
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None

FIREWALL = "The NUC's firewall refusing devices on the home network: noise, with their addresses."
APPARMOR = "Another program on the NUC, not Perfect Day."
TEARDOWN = "Docker tidying up an old container after a deploy: harmless, about 2 a day."
STARTING = [
    ("drop", "[UFW ", "nuc:kernel", FIREWALL),
    ("drop", 'profile="who"', "nuc:kernel", APPARMOR),
    ("drop", 'profile="/usr/sbin/cupsd"', "nuc:kernel", APPARMOR),
    ("quiet", "error unmounting container", "nuc:docker.service", TEARDOWN),
    ("quiet", "reading from a closed fifo", "nuc:docker.service", TEARDOWN),
    ("quiet", "is already in progress", "nuc:docker.service", TEARDOWN),
]


def upgrade() -> None:
    table = op.create_table(
        "log_rules",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("contains", sa.Text(), nullable=False),
        sa.Column("service", sa.Text(), nullable=False, server_default=""),
        sa.Column("severities", postgresql.ARRAY(sa.Text()), nullable=False, server_default="{}"),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.CheckConstraint("action IN ('quiet', 'drop')", name="ck_log_rules_action"),
    )
    op.bulk_insert(
        table,
        [
            {"id": uuid.uuid4(), "action": a, "contains": c, "service": s, "note": n}
            for a, c, s, n in STARTING
        ],
    )


def downgrade() -> None:
    op.drop_table("log_rules")
