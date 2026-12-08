"""Alembic bootstrap tests: fresh installs and pre-Alembic upgrades."""

from __future__ import annotations

import sqlite3

from sqlalchemy import create_engine

from app.storage.base import Base
from app.storage.migrate import run_migrations


def _tables(path) -> set[str]:
    with sqlite3.connect(path) as connection:
        return {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }


def test_fresh_database_is_created_by_migrations(data_dir):
    database = data_dir / "metrics.db"
    run_migrations(database)

    tables = _tables(database)
    assert {
        "alembic_version",
        "receivers",
        "metric_definitions",
        "event_journal",
        "event_observations",
        "metric_state",
        "ingest_errors",
        "probe_state",
    } <= tables


def test_pre_alembic_database_missing_newer_tables_is_upgraded(data_dir):
    database = data_dir / "older.db"
    engine = create_engine(f"sqlite:///{database.as_posix()}")
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP TABLE admin_audit")
    engine.dispose()

    run_migrations(database)

    assert "admin_audit" in _tables(database)
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() is not None


def test_legacy_database_is_stamped_without_losing_data(data_dir):
    database = data_dir / "legacy.db"
    engine = create_engine(f"sqlite:///{database.as_posix()}")
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE legacy_marker (id INTEGER PRIMARY KEY, note TEXT)"
        )
        connection.exec_driver_sql("INSERT INTO legacy_marker (id, note) VALUES (1, 'keep')")
    engine.dispose()

    run_migrations(database)

    assert "alembic_version" in _tables(database)
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT note FROM legacy_marker").fetchone() == ("keep",)
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() is not None
