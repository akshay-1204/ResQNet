"""Initialize LangGraph checkpoint tables in an explicitly named database.

Run manually: python -m app.ai.workflows.setup_checkpoints --database DATABASE_NAME
The database connection comes from the existing application configuration.
"""

import argparse

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import connect
from psycopg.rows import dict_row

from app.core.safe_diagnostics import sanitize_diagnostic
from app.database.database import engine


def setup_checkpoints(expected_database: str) -> None:
    if not expected_database or engine.url.database != expected_database:
        raise ValueError("The expected database must match the configured database")
    url = engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    try:
        with connect(url, autocommit=True, row_factory=dict_row) as connection:
            row = connection.execute("SELECT current_database()").fetchone()
            if row["current_database"] != expected_database:
                raise ValueError("The connected database does not match the expected database")
            PostgresSaver(connection).setup()
    except Exception as exc:
        # Driver exceptions can include connection targets or server details.
        # Keep diagnostics useful without forwarding provider/connection text.
        message = sanitize_diagnostic(
            f"Checkpoint setup failed ({type(exc).__name__}); connection details withheld"
        )
        raise RuntimeError(message) from None


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialize PostgreSQL checkpoint tables")
    parser.add_argument("--database", required=True, help="Exact configured database name")
    args = parser.parse_args()
    setup_checkpoints(args.database)
    print(f"Checkpoint tables initialized in {args.database}.")


if __name__ == "__main__":
    main()
