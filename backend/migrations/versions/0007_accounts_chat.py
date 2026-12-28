"""Accounts, bearer sessions and chat intake drafts."""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def _existing_tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _existing_indexes(table: str) -> set[str]:
    return {index["name"] for index in sa.inspect(op.get_bind()).get_indexes(table)}


def upgrade():
    """Create the auth and chat-draft tables.

    The API creates the auth tables on startup via ``create_all`` before a
    migration may have run, so skip tables and indexes that already exist.
    """
    tables = _existing_tables()
    if "accounts" not in tables:
        op.create_table(
            "accounts",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("email", sa.String(), nullable=False),
            sa.Column("display_name", sa.String(), nullable=False),
            sa.Column("password_hash", sa.String(), nullable=False),
            sa.Column("password_salt", sa.String(), nullable=False),
            sa.Column("personalization_enabled", sa.Boolean(), nullable=False),
            sa.Column("created_at", sa.String(), nullable=False),
            sa.Column("updated_at", sa.String(), nullable=False),
        )
    if "ix_accounts_email" not in _existing_indexes("accounts"):
        op.create_index("ix_accounts_email", "accounts", ["email"], unique=True)

    if "auth_tokens" not in tables:
        op.create_table(
            "auth_tokens",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column(
                "account_id",
                sa.String(),
                sa.ForeignKey("accounts.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("token_hash", sa.String(), nullable=False),
            sa.Column("device_name", sa.String(), nullable=False),
            sa.Column("created_at", sa.String(), nullable=False),
            sa.Column("last_used_at", sa.String(), nullable=True),
            sa.Column("expires_at", sa.String(), nullable=False),
            sa.Column("revoked_at", sa.String(), nullable=True),
        )
    indexes = _existing_indexes("auth_tokens")
    if "ix_auth_tokens_account_id" not in indexes:
        op.create_index("ix_auth_tokens_account_id", "auth_tokens", ["account_id"])
    if "ix_auth_tokens_token_hash" not in indexes:
        op.create_index("ix_auth_tokens_token_hash", "auth_tokens", ["token_hash"], unique=True)

    if "chat_drafts" not in tables:
        op.create_table(
            "chat_drafts",
            sa.Column(
                "session_id",
                sa.String(),
                sa.ForeignKey("sessions.id", ondelete="CASCADE"),
                primary_key=True,
            ),
            sa.Column("owner_id", sa.String(), nullable=False),
            sa.Column("payload", sa.JSON(), nullable=False),
            sa.Column("awaiting", sa.String(), nullable=True),
            sa.Column("updated_at", sa.String(), nullable=False),
        )
    if "ix_chat_drafts_owner_id" not in _existing_indexes("chat_drafts"):
        op.create_index("ix_chat_drafts_owner_id", "chat_drafts", ["owner_id"])


def downgrade():
    op.drop_table("chat_drafts")
    op.drop_table("auth_tokens")
    op.drop_table("accounts")
