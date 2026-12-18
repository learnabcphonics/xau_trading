from __future__ import annotations

import sqlite3

import pytest

from src.core.database import SQLiteDatabase
from src.core.errors import PersistenceError


def test_transaction_rolls_back_when_an_error_occurs(tmp_path):
    database = SQLiteDatabase(tmp_path / "test.sqlite3")

    with pytest.raises(RuntimeError, match="abort transaction"):
        with database.transaction() as connection:
            connection.execute("CREATE TABLE sample (value INTEGER)")
            raise RuntimeError("abort transaction")

    with database.session() as connection:
        with pytest.raises(sqlite3.OperationalError, match="no such table"):
            connection.execute("SELECT * FROM sample")
    database.close()


def test_failed_commit_rolls_back_and_keeps_connection_usable(tmp_path):
    database = SQLiteDatabase(tmp_path / "failed-commit.sqlite3")
    with database.transaction() as connection:
        connection.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
        connection.execute(
            "CREATE TABLE child (parent_id INTEGER REFERENCES parent(id) "
            "DEFERRABLE INITIALLY DEFERRED)"
        )

    with pytest.raises(sqlite3.IntegrityError):
        with database.transaction() as connection:
            connection.execute("INSERT INTO child VALUES (1)")

    with database.transaction() as connection:
        connection.execute("INSERT INTO parent VALUES (1)")
        child_count = connection.execute("SELECT COUNT(*) FROM child").fetchone()[0]

    assert child_count == 0
    database.close()


def test_closed_database_raises_a_compatible_persistence_error(tmp_path):
    database = SQLiteDatabase(tmp_path / "closed.sqlite3")
    database.close()

    with pytest.raises(PersistenceError, match="SQLite database is closed"):
        with database.session():
            pass


def test_migrations_are_applied_once_per_namespace(tmp_path):
    database = SQLiteDatabase(tmp_path / "test.sqlite3")
    applied: list[str] = []

    def create_risk_table(connection: sqlite3.Connection) -> None:
        applied.append("risk")
        connection.execute("CREATE TABLE risk_data (value INTEGER)")

    database.migrate("risk", {1: create_risk_table})
    database.migrate("risk", {1: create_risk_table})

    with database.session() as connection:
        rows = connection.execute(
            "SELECT namespace, version FROM core_schema_migrations"
        ).fetchall()
    assert applied == ["risk"]
    assert [(row["namespace"], row["version"]) for row in rows] == [("risk", 1)]
    database.close()


def test_failed_migration_rolls_back_schema_and_version_tracking(tmp_path):
    database = SQLiteDatabase(tmp_path / "failed-migration.sqlite3")

    def fail_after_creating_table(connection: sqlite3.Connection) -> None:
        connection.execute("CREATE TABLE partial_migration (value INTEGER)")
        raise RuntimeError("migration failed")

    with pytest.raises(RuntimeError, match="migration failed"):
        database.migrate("risk", {1: fail_after_creating_table})

    with database.session() as connection:
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    assert "partial_migration" not in tables
    assert "core_schema_migrations" not in tables
    database.close()


def test_migration_runner_accepts_legacy_schema_version(tmp_path):
    database = SQLiteDatabase(tmp_path / "legacy.sqlite3")
    with database.transaction() as connection:
        connection.execute("CREATE TABLE risk_state (value INTEGER)")
        connection.execute("INSERT INTO risk_state VALUES (7)")
        connection.execute("PRAGMA user_version=1")

    def ensure_risk_table(connection: sqlite3.Connection) -> None:
        connection.execute("CREATE TABLE IF NOT EXISTS risk_state (value INTEGER)")

    database.migrate(
        "risk",
        {1: ensure_risk_table},
        legacy_version=database.schema_version,
    )
    with database.session() as connection:
        value = connection.execute("SELECT value FROM risk_state").fetchone()[0]
    assert value == 7
    database.close()
