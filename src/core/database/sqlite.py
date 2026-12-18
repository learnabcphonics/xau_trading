from __future__ import annotations

from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from pathlib import Path
import sqlite3
from typing import TypeAlias

from src.core.errors import PersistenceError

Migration: TypeAlias = Callable[[sqlite3.Connection], None]


class SQLiteDatabase:
    """Own a SQLite connection and provide sessions, transactions, and migrations."""

    def __init__(self, database_path: str | Path, timeout: float = 30.0) -> None:
        self.path = Path(database_path)
        if str(database_path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)

        self._connection = sqlite3.connect(str(database_path), timeout=timeout)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.execute("PRAGMA synchronous=FULL")
        self._connection.execute("PRAGMA foreign_keys=ON")
        self._closed = False

    @property
    def schema_version(self) -> int:
        with self.session() as connection:
            return int(connection.execute("PRAGMA user_version").fetchone()[0])

    @contextmanager
    def session(self) -> Generator[sqlite3.Connection, None, None]:
        self._ensure_open()
        yield self._connection

    @contextmanager
    def transaction(self) -> Generator[sqlite3.Connection, None, None]:
        self._ensure_open()
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            yield self._connection
        except BaseException:
            self._connection.rollback()
            raise
        else:
            try:
                self._connection.commit()
            except sqlite3.Error:
                try:
                    self._connection.rollback()
                except sqlite3.Error as rollback_error:
                    raise PersistenceError(
                        "Failed to roll back SQLite transaction after commit failure."
                    ) from rollback_error
                raise

    def migrate(
        self,
        namespace: str,
        migrations: Mapping[int, Migration],
        legacy_version: int = 0,
    ) -> None:
        if not namespace.strip():
            raise ValueError("Migration namespace must not be empty.")
        if not migrations:
            return
        if any(version < 1 for version in migrations):
            raise ValueError("Migration versions must be positive integers.")

        latest_version = max(migrations)
        with self.transaction() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS core_schema_migrations (
                    namespace TEXT PRIMARY KEY,
                    version INTEGER NOT NULL CHECK (version >= 0)
                )
                """
            )
            row = connection.execute(
                "SELECT version FROM core_schema_migrations WHERE namespace=?",
                (namespace,),
            ).fetchone()
            if row is None:
                if legacy_version > latest_version:
                    raise PersistenceError(
                        f"{namespace} database schema version {legacy_version} "
                        f"is newer than supported ({latest_version})."
                    )
                current_version = 0
                connection.execute(
                    "INSERT INTO core_schema_migrations (namespace, version) "
                    "VALUES (?, ?)",
                    (namespace, current_version),
                )
            else:
                current_version = int(row["version"])

            if current_version > latest_version:
                raise PersistenceError(
                    f"{namespace} database schema version {current_version} "
                    f"is newer than supported ({latest_version})."
                )

            for version, migration in sorted(migrations.items()):
                if version <= current_version:
                    continue
                if version != current_version + 1:
                    raise PersistenceError(
                        f"Missing {namespace} database migration "
                        f"{current_version + 1}."
                    )
                migration(connection)
                connection.execute(
                    "UPDATE core_schema_migrations SET version=? WHERE namespace=?",
                    (version, namespace),
                )
                current_version = version

    def close(self) -> None:
        if not self._closed:
            self._connection.close()
            self._closed = True

    def _ensure_open(self) -> None:
        if self._closed:
            raise PersistenceError("SQLite database is closed.")
