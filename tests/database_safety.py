"""Shared, fail-closed database target assertions for integration tests."""

from __future__ import annotations

import os

from sqlalchemy import create_engine, text


def assert_application_test_database(engine) -> None:
    """Require the expected source DB and an isolated loopback CI service.

    Existing local tests derive ``resqnet_test_db`` from the application's
    configured URL and verify ``current_database()`` before fixture writes.
    CI uses a separate, disposable base DB so those tests never need to name
    or connect to a permanent database.
    """
    if os.getenv("RESQNET_CI") == "1":
        if engine.url.database != "resqnet_ci_app_db":
            raise RuntimeError("CI database URL must target resqnet_ci_app_db")
        if engine.url.host not in {"127.0.0.1", "localhost"}:
            raise RuntimeError("CI database host must be the local PostgreSQL service")
        try:
            expected_port = int(os.environ["RESQNET_CI_DATABASE_PORT"])
        except (KeyError, ValueError):
            raise RuntimeError("CI database service port is missing or invalid") from None
        if not 1 <= expected_port <= 65535 or engine.url.port != expected_port:
            raise RuntimeError("CI database port must match the job-local PostgreSQL service")
        if engine.url.password is not None:
            raise RuntimeError("CI database URLs must not contain credentials")
        nonce = os.getenv("RESQNET_CI_DATABASE_NONCE", "")
        if len(nonce) < 32:
            raise RuntimeError("CI disposable database identity nonce is missing")

        test_engine = create_engine(
            engine.url.set(database="resqnet_test_db"), hide_parameters=True
        )
        try:
            for target_engine, expected_database in (
                (engine, "resqnet_ci_app_db"),
                (test_engine, "resqnet_test_db"),
            ):
                with target_engine.connect() as connection:
                    actual_database = connection.execute(
                        text("SELECT current_database()")
                    ).scalar_one()
                    marker = connection.execute(
                        text(
                            "SELECT nonce FROM public.resqnet_ci_identity_guard "
                            "WHERE database_name = :database_name"
                        ),
                        {"database_name": expected_database},
                    ).scalar_one_or_none()
                    if actual_database != expected_database or marker != nonce:
                        raise RuntimeError(
                            "Connected database is not attested as this job's disposable CI database"
                        )
        finally:
            test_engine.dispose()
        return

    if engine.url.database != "resqnet_db":
        raise RuntimeError("Unexpected local application database target")
