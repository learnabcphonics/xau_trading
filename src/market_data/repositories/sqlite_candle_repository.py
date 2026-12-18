from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
import sqlite3

from src.core.database import SQLiteDatabase
from src.core.errors import PersistenceError
from src.core.time import ensure_utc
from src.market_data.models import Candle, Timeframe

from ..ports import CandleRepository


DEFAULT_MARKET_DATA_DB_PATH = Path("data/market/market_data.sqlite3")


class SQLiteCandleRepository(CandleRepository):
    """Persist native market-data candles in a local SQLite database."""

    def __init__(
        self,
        database: str | Path | SQLiteDatabase = DEFAULT_MARKET_DATA_DB_PATH,
    ) -> None:
        self._owns_database = not isinstance(database, SQLiteDatabase)
        self.database = (
            database if isinstance(database, SQLiteDatabase) else SQLiteDatabase(database)
        )
        self.path = self.database.path
        try:
            self._initialize_schema()
        except BaseException:
            if self._owns_database:
                self.database.close()
            raise

    def _initialize_schema(self) -> None:
        self.database.migrate(
            namespace="market_data",
            migrations={
                1: self._create_initial_schema,
                2: self._create_backfill_state,
            },
            legacy_version=self.database.schema_version,
        )

    @staticmethod
    def _create_initial_schema(connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS market_candles (
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                open_time_utc TEXT NOT NULL,
                open REAL NOT NULL,
                high REAL NOT NULL,
                low REAL NOT NULL,
                close REAL NOT NULL,
                tick_volume INTEGER NOT NULL CHECK (tick_volume >= 0),
                spread_points INTEGER NOT NULL CHECK (spread_points >= 0),
                real_volume INTEGER NOT NULL CHECK (real_volume >= 0),
                PRIMARY KEY (symbol, timeframe, open_time_utc)
            )
            """
        )

    @staticmethod
    def _create_backfill_state(connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS market_data_backfills (
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                from_utc TEXT NOT NULL,
                to_utc TEXT NOT NULL,
                next_from_utc TEXT NOT NULL,
                PRIMARY KEY (symbol, timeframe)
            )
            """
        )

    def upsert_candles(self, candles: Sequence[Candle]) -> int:
        bars = tuple(candles)
        if not bars:
            return 0

        seen_keys: set[tuple[str, Timeframe, datetime]] = set()
        records: list[tuple[str, str, str, float, float, float, float, int, int, int]] = []
        for candle in bars:
            if not isinstance(candle, Candle):
                raise ValueError("Only Candle values can be persisted.")
            key = (candle.symbol, candle.timeframe, candle.open_time_utc)
            if key in seen_keys:
                raise ValueError(
                    "Cannot persist duplicate candle keys in one batch: "
                    f"{candle.symbol}/{candle.timeframe.value}/"
                    f"{candle.open_time_utc.isoformat()}."
                )
            seen_keys.add(key)
            records.append(
                (
                    candle.symbol,
                    candle.timeframe.value,
                    candle.open_time_utc.isoformat(),
                    float(candle.open),
                    float(candle.high),
                    float(candle.low),
                    float(candle.close),
                    candle.tick_volume,
                    candle.spread_points,
                    candle.real_volume,
                )
            )

        with self.database.transaction() as connection:
            connection.executemany(
                """
                INSERT INTO market_candles (
                    symbol, timeframe, open_time_utc, open, high, low, close,
                    tick_volume, spread_points, real_volume
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol, timeframe, open_time_utc) DO UPDATE SET
                    open=excluded.open,
                    high=excluded.high,
                    low=excluded.low,
                    close=excluded.close,
                    tick_volume=excluded.tick_volume,
                    spread_points=excluded.spread_points,
                    real_volume=excluded.real_volume
                """,
                records,
            )
        return len(records)

    def get_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        from_utc: datetime,
        to_utc: datetime,
    ) -> list[Candle]:
        if not symbol.strip():
            raise ValueError("Symbol must not be empty.")
        if not isinstance(timeframe, Timeframe):
            raise ValueError("Timeframe must be a Timeframe.")
        start = _normalize_utc(from_utc, "from_utc")
        end = _normalize_utc(to_utc, "to_utc")
        if start > end:
            raise ValueError("from_utc must be earlier than or equal to to_utc.")

        with self.database.session() as connection:
            rows = connection.execute(
                """
                SELECT symbol, timeframe, open_time_utc, open, high, low, close,
                       tick_volume, spread_points, real_volume
                FROM market_candles
                WHERE symbol=? AND timeframe=?
                    AND open_time_utc>=? AND open_time_utc<=?
                ORDER BY open_time_utc ASC
                """,
                (
                    symbol,
                    timeframe.value,
                    start.isoformat(),
                    end.isoformat(),
                ),
            ).fetchall()
        return [_candle_from_row(row) for row in rows]

    def get_latest_open_time(
        self,
        symbol: str,
        timeframe: Timeframe,
    ) -> datetime | None:
        if not symbol.strip():
            raise ValueError("Symbol must not be empty.")
        if not isinstance(timeframe, Timeframe):
            raise ValueError("Timeframe must be a Timeframe.")
        with self.database.session() as connection:
            row = connection.execute(
                """
                SELECT MAX(open_time_utc) AS latest_open_time_utc
                FROM market_candles
                WHERE symbol=? AND timeframe=?
                """,
                (symbol, timeframe.value),
            ).fetchone()
        if row is None or row["latest_open_time_utc"] is None:
            return None
        try:
            return _normalize_utc(
                datetime.fromisoformat(str(row["latest_open_time_utc"])),
                "stored open_time_utc",
            )
        except (TypeError, ValueError, OverflowError) as error:
            raise PersistenceError("Stored market-data timestamp is invalid.") from error

    def count_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        from_utc: datetime,
        to_utc: datetime,
    ) -> int:
        if not symbol.strip():
            raise ValueError("Symbol must not be empty.")
        if not isinstance(timeframe, Timeframe):
            raise ValueError("Timeframe must be a Timeframe.")
        start = _normalize_utc(from_utc, "from_utc")
        end = _normalize_utc(to_utc, "to_utc")
        if start > end:
            raise ValueError("from_utc must be earlier than or equal to to_utc.")
        with self.database.session() as connection:
            row = connection.execute(
                """
                SELECT COUNT(*) AS candle_count
                FROM market_candles
                WHERE symbol=? AND timeframe=?
                    AND open_time_utc>=? AND open_time_utc<=?
                """,
                (
                    symbol,
                    timeframe.value,
                    start.isoformat(),
                    end.isoformat(),
                ),
            ).fetchone()
        return int(row["candle_count"])

    def get_candle_time_bounds(
        self,
        symbol: str,
        timeframe: Timeframe,
        from_utc: datetime,
        to_utc: datetime,
    ) -> tuple[datetime | None, datetime | None]:
        if not symbol.strip():
            raise ValueError("Symbol must not be empty.")
        if not isinstance(timeframe, Timeframe):
            raise ValueError("Timeframe must be a Timeframe.")
        start = _normalize_utc(from_utc, "from_utc")
        end = _normalize_utc(to_utc, "to_utc")
        if start > end:
            raise ValueError("from_utc must be earlier than or equal to to_utc.")
        with self.database.session() as connection:
            row = connection.execute(
                """
                SELECT MIN(open_time_utc) AS first_open_time_utc,
                       MAX(open_time_utc) AS last_open_time_utc
                FROM market_candles
                WHERE symbol=? AND timeframe=?
                    AND open_time_utc>=? AND open_time_utc<=?
                """,
                (
                    symbol,
                    timeframe.value,
                    start.isoformat(),
                    end.isoformat(),
                ),
            ).fetchone()
        if row is None or row["first_open_time_utc"] is None:
            return None, None
        try:
            first = _normalize_utc(
                datetime.fromisoformat(str(row["first_open_time_utc"])),
                "first stored open_time_utc",
            )
            last = _normalize_utc(
                datetime.fromisoformat(str(row["last_open_time_utc"])),
                "last stored open_time_utc",
            )
        except (TypeError, ValueError, OverflowError) as error:
            raise PersistenceError("Stored market-data timestamp is invalid.") from error
        return first, last

    def get_backfill_progress(
        self,
        symbol: str,
        timeframe: Timeframe,
    ) -> tuple[datetime, datetime, datetime] | None:
        self._validate_series(symbol, timeframe)
        with self.database.session() as connection:
            row = connection.execute(
                """
                SELECT from_utc, to_utc, next_from_utc
                FROM market_data_backfills
                WHERE symbol=? AND timeframe=?
                """,
                (symbol, timeframe.value),
            ).fetchone()
        if row is None:
            return None
        try:
            values = tuple(
                _normalize_utc(
                    datetime.fromisoformat(str(row[column])),
                    column,
                )
                for column in ("from_utc", "to_utc", "next_from_utc")
            )
            return values[0], values[1], values[2]
        except (TypeError, ValueError, OverflowError) as error:
            raise PersistenceError("Stored market-data backfill state is invalid.") from error

    def begin_backfill(
        self,
        symbol: str,
        timeframe: Timeframe,
        from_utc: datetime,
        to_utc: datetime,
    ) -> tuple[datetime, datetime, datetime]:
        self._validate_series(symbol, timeframe)
        start = _normalize_utc(from_utc, "from_utc")
        end = _normalize_utc(to_utc, "to_utc")
        if start > end:
            raise ValueError("from_utc must be earlier than or equal to to_utc.")
        with self.database.transaction() as connection:
            connection.execute(
                """
                INSERT INTO market_data_backfills (
                    symbol, timeframe, from_utc, to_utc, next_from_utc
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(symbol, timeframe) DO NOTHING
                """,
                (
                    symbol,
                    timeframe.value,
                    start.isoformat(),
                    end.isoformat(),
                    start.isoformat(),
                ),
            )
        progress = self.get_backfill_progress(symbol, timeframe)
        if progress is None:
            raise PersistenceError("Could not initialize market-data backfill state.")
        return progress

    def advance_backfill(
        self,
        symbol: str,
        timeframe: Timeframe,
        expected_from_utc: datetime,
        next_from_utc: datetime,
    ) -> None:
        self._validate_series(symbol, timeframe)
        expected_start = _normalize_utc(expected_from_utc, "expected_from_utc")
        next_start = _normalize_utc(next_from_utc, "next_from_utc")
        if next_start <= expected_start:
            raise ValueError("next_from_utc must be later than expected_from_utc.")
        with self.database.transaction() as connection:
            cursor = connection.execute(
                """
                UPDATE market_data_backfills
                SET next_from_utc=?
                WHERE symbol=? AND timeframe=? AND next_from_utc=?
                """,
                (
                    next_start.isoformat(),
                    symbol,
                    timeframe.value,
                    expected_start.isoformat(),
                ),
            )
            if cursor.rowcount != 1:
                raise PersistenceError(
                    "Market-data backfill cursor changed or state does not exist."
                )

    def finish_backfill(self, symbol: str, timeframe: Timeframe) -> None:
        self._validate_series(symbol, timeframe)
        with self.database.transaction() as connection:
            connection.execute(
                "DELETE FROM market_data_backfills WHERE symbol=? AND timeframe=?",
                (symbol, timeframe.value),
            )

    @staticmethod
    def _validate_series(symbol: str, timeframe: Timeframe) -> None:
        if not symbol.strip():
            raise ValueError("Symbol must not be empty.")
        if not isinstance(timeframe, Timeframe):
            raise ValueError("Timeframe must be a Timeframe.")

    def close(self) -> None:
        if self._owns_database:
            self.database.close()


def _normalize_utc(value: datetime, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware.")
    return ensure_utc(value)


def _candle_from_row(row: sqlite3.Row) -> Candle:
    try:
        return Candle(
            symbol=str(row["symbol"]),
            timeframe=Timeframe(str(row["timeframe"])),
            open_time_utc=datetime.fromisoformat(str(row["open_time_utc"])),
            open=float(row["open"]),
            high=float(row["high"]),
            low=float(row["low"]),
            close=float(row["close"]),
            tick_volume=int(row["tick_volume"]),
            spread_points=int(row["spread_points"]),
            real_volume=int(row["real_volume"]),
        )
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise PersistenceError("Stored market-data candle is invalid.") from error
