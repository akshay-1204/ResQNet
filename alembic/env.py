
from logging.config import fileConfig
import os

from alembic import context
from sqlalchemy import create_engine

from app.database.database import Base, engine as app_engine


# Import models so they are registered with Base.metadata
import app.models.models

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

# Use a separate database when an explicit test URL is provided.
test_database_url = os.getenv("RESQNET_TEST_DATABASE_URL")

engine = (
    create_engine(test_database_url)
    if test_database_url
    else app_engine
)


def run_migrations_offline():
    context.configure(
        url=engine.url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
