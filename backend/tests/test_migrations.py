from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

from worthpilot.auth import AccountStore
from worthpilot.persistence import migrate


def _config(database_url: str) -> Config:
    backend = Path(__file__).resolve().parents[1]
    config = Config(str(backend / "alembic.ini"))
    config.set_main_option("script_location", str(backend / "migrations"))
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return config


def _tables(database_url: str) -> set[str]:
    engine = create_engine(database_url)
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def _version(database_url: str) -> str:
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            row = connection.exec_driver_sql("SELECT version_num FROM alembic_version").first()
        return row[0]
    finally:
        engine.dispose()


def test_fresh_database_migrates_to_head(tmp_path):
    url = f"sqlite:///{tmp_path / 'business.sqlite3'}"
    migrate(url)
    assert _version(url) == "0007"
    assert {"accounts", "auth_tokens", "chat_drafts", "price_watches"} <= _tables(url)


def test_upgrade_skips_auth_tables_created_before_alembic(tmp_path):
    url = f"sqlite:///{tmp_path / 'business.sqlite3'}"
    command.upgrade(_config(url), "0001")
    store = AccountStore(url)
    store.create_schema()
    issued = store.register("buyer@example.com", "correct-horse")
    command.upgrade(_config(url), "head")
    assert store.authenticate(issued["token"])["email"] == "buyer@example.com"
    store.close()
    assert _version(url) == "0007"
    assert "chat_drafts" in _tables(url)


def test_upgrade_completes_partial_0007_state(tmp_path):
    url = f"sqlite:///{tmp_path / 'business.sqlite3'}"
    command.upgrade(_config(url), "0006")
    store = AccountStore(url)
    store.create_schema()
    store.close()
    migrate(url)
    assert _version(url) == "0007"
    assert "chat_drafts" in _tables(url)
    engine = create_engine(url)
    try:
        columns = {column["name"] for column in inspect(engine).get_columns("chat_drafts")}
    finally:
        engine.dispose()
    assert {"session_id", "owner_id", "payload", "awaiting", "updated_at"} <= columns
