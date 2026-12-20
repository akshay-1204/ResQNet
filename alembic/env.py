
from logging.config import fileConfig
import os

from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from app.database.database import Base, engine as app_engine


# Import models so they are registered with Base.metadata
import app.models.models

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata
LANGGRAPH_OWNED_TABLES = {
    "checkpoints",
    "checkpoint_blobs",
    "checkpoint_writes",
    "checkpoint_migrations",
}


def include_object(object_, name, type_, reflected, compare_to):
    """Keep LangGraph checkpoint DDL outside application Alembic ownership."""
    if type_ == "table" and name in LANGGRAPH_OWNED_TABLES:
        return False
    return True

database_url = os.getenv("RESQNET_MIGRATION_DATABASE_URL")
if not database_url:
    raise RuntimeError("Set RESQNET_MIGRATION_DATABASE_URL explicitly; implicit application DB migrations are disabled")
parsed_url = make_url(database_url)
if parsed_url.database == "resqnet_db" and os.getenv("RESQNET_ALLOW_APPLICATION_MIGRATION") != "1":
    raise RuntimeError("Refusing migration against resqnet_db without explicit application migration authorization")

engine = create_engine(parsed_url, hide_parameters=True)


def run_migrations_offline():
    context.configure(
        url=engine.url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        include_object=include_object,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            include_object=include_object,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

engine.dispose()
