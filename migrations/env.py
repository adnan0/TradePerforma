import os

from alembic import context
from sqlalchemy import create_engine

from trade_performer.infrastructure.config.settings import get_settings
from trade_performer.infrastructure.persistence.tables import Base


def database_url() -> str:
    return os.environ.get("ALEMBIC_DATABASE_URL") or get_settings().database_url.get_secret_value()


with create_engine(database_url()).connect() as connection:
    context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()
