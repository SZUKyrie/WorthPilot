"""Price watch tasks and notification send log."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "price_watches",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("owner_id", sa.String(), nullable=False),
        sa.Column(
            "session_id",
            sa.String(),
            sa.ForeignKey("sessions.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("source_item_id", sa.String(), nullable=False),
        sa.Column("market", sa.String(), nullable=False),
        sa.Column("currency", sa.String(), nullable=False),
        sa.Column("url", sa.String(), nullable=False),
        sa.Column("target_price", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("updated_at", sa.String(), nullable=False),
        sa.Column("expires_at", sa.String(), nullable=True),
        sa.Column("paused_at", sa.String(), nullable=True),
        sa.Column("cancelled_at", sa.String(), nullable=True),
        sa.Column("last_checked_at", sa.String(), nullable=True),
        sa.Column("last_price", sa.String(), nullable=True),
        sa.Column("last_observed_at", sa.String(), nullable=True),
        sa.Column("last_notified_at", sa.String(), nullable=True),
    )
    op.create_index("ix_price_watches_owner_id", "price_watches", ["owner_id"])
    op.create_index("ix_price_watches_session_id", "price_watches", ["session_id"])
    op.create_index("ix_price_watches_status", "price_watches", ["status"])

    op.create_table(
        "watch_notifications",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("owner_id", sa.String(), nullable=False),
        sa.Column(
            "watch_id",
            sa.String(),
            sa.ForeignKey("price_watches.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("dedupe_key", sa.String(), nullable=False),
        sa.Column("channel", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.String(), nullable=True),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("source_item_id", sa.String(), nullable=False),
        sa.Column("market", sa.String(), nullable=False),
        sa.Column("currency", sa.String(), nullable=False),
        sa.Column("target_price", sa.String(), nullable=False),
        sa.Column("current_price", sa.String(), nullable=False),
        sa.Column("observed_at", sa.String(), nullable=False),
        sa.Column("url", sa.String(), nullable=False),
        sa.Column("message", sa.String(), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("updated_at", sa.String(), nullable=False),
        sa.Column("last_attempt_at", sa.String(), nullable=True),
        sa.Column("sent_at", sa.String(), nullable=True),
        sa.UniqueConstraint("owner_id", "dedupe_key"),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_watch_notifications_owner_id", "watch_notifications", ["owner_id"])
    op.create_index("ix_watch_notifications_watch_id", "watch_notifications", ["watch_id"])
    op.create_index("ix_watch_notifications_status", "watch_notifications", ["status"])


def downgrade():
    op.drop_table("watch_notifications")
    op.drop_table("price_watches")
