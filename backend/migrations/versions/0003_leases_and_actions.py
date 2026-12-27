"""Lease-based run ownership and idempotent user actions."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("runs", sa.Column("lease_expires_at", sa.String(), nullable=True))
    op.add_column(
        "runs", sa.Column("attempts", sa.Integer(), nullable=False, server_default="0")
    )
    op.create_table(
        "run_actions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "run_id", sa.String(), sa.ForeignKey("runs.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("owner_id", sa.String(), nullable=False),
        sa.Column("idempotency_key", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("answers", sa.String(), nullable=False),
        sa.Column("consumed_at", sa.String(), nullable=True),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.UniqueConstraint("run_id", "idempotency_key"),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_run_actions_run_id", "run_actions", ["run_id"])


def downgrade():
    op.drop_table("run_actions")
    op.drop_column("runs", "attempts")
    op.drop_column("runs", "lease_expires_at")
