"""Persist bounded DAG plans, outcomes and review decisions."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "runs", sa.Column("agent_engine", sa.String(), nullable=False, server_default="action_loop")
    )
    op.create_table(
        "execution_records",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "run_id", sa.String(), sa.ForeignKey("runs.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("owner_id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_execution_records_run_id", "execution_records", ["run_id"])


def downgrade():
    op.drop_table("execution_records")
    op.drop_column("runs", "agent_engine")
