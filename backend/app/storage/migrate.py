"""Run Alembic migrations before the async engine connects.

Two deployment shapes are supported:

* a brand-new data directory: the migration chain creates every table;
* a database created by releases before Alembic was wired: the schema is
  known-good, so it is stamped with the current head instead of being
  re-created. The stamp only happens when every expected table is present.
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config

from app.storage.base import Base

logger = logging.getLogger(__name__)

BACKEND_ROOT = Path(__file__).resolve().parents[2]
INITIAL_REVISION = "fe428783a525"
# Tables added after the first Alembic revision. A pre-Alembic database may not
# have them, so stamp the initial revision and let upgrade create them.
POST_INITIAL_TABLES = {"admin_audit"}


def _table_names(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {row[0] for row in rows}


def _alembic_config(database_file: Path) -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_file.as_posix()}")
    return config


def run_migrations(database_file: Path) -> None:
    database_file.parent.mkdir(parents=True, exist_ok=True)
    config = _alembic_config(database_file)

    expected = set(Base.metadata.tables)
    with sqlite3.connect(database_file) as connection:
        tables = _table_names(connection)
    has_version = "alembic_version" in tables

    if tables and not has_version:
        missing = expected - tables - POST_INITIAL_TABLES
        if missing:
            raise RuntimeError(
                "database has an unrecognised pre-Alembic schema; missing tables: "
                + ", ".join(sorted(missing))
            )
        if POST_INITIAL_TABLES - tables:
            command.stamp(config, INITIAL_REVISION)
            command.upgrade(config, "head")
            logger.info("upgraded legacy database %s to Alembic head", database_file)
        else:
            command.stamp(config, "head")
            logger.info("stamped legacy database %s at Alembic head", database_file)
        return

    command.upgrade(config, "head")
    logger.info("alembic up to date at %s", database_file)
