"""Price observations for local price history and buying timing."""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "price_observations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("owner_id", sa.String(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("source_item_id", sa.String(), nullable=False),
        sa.Column("market", sa.String(), nullable=False),
        sa.Column("currency", sa.String(), nullable=False),
        sa.Column("category", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=True),
        sa.Column("price", sa.String(), nullable=False),
        sa.Column("observed_on", sa.String(), nullable=False),
        sa.Column("observed_at", sa.String(), nullable=False),
        sa.Column("run_id", sa.String(), nullable=True),
        sa.UniqueConstraint("owner_id", "source", "source_item_id", "observed_on"),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_price_observations_owner_id", "price_observations", ["owner_id"])
    op.create_index(
        "ix_price_observations_series",
        "price_observations",
        ["owner_id", "source", "source_item_id"],
    )


def downgrade():
    op.drop_table("price_observations")
