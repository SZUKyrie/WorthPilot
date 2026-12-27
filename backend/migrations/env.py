from alembic import context
from sqlalchemy import create_engine

from worthpilot.config import Settings
from worthpilot.persistence import Base

configuration = context.config
url = configuration.get_main_option("sqlalchemy.url")
if not url:
    settings = Settings()
    settings.storage.mkdir(parents=True, exist_ok=True)
    url = settings.database_url

engine = create_engine(url)
with engine.connect() as connection:
    context.configure(connection=connection, target_metadata=Base.metadata, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()
