from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
import json
from pathlib import Path
import sqlite3

from src.core.database import SQLiteDatabase
from src.core.errors import PersistenceError
from src.core.time import ensure_utc
from src.market_data.models import Candle, MarketDataSyncManifest, Timeframe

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
                3: self._drop_backfill_state,
                4: self._create_sync_runs,
            },
            legacy_version=self.database.schema_version,
        )

    @staticmethod
    def _validate_series(symbol: str, timeframe: Timeframe) -> None:
        if not symbol.strip():
            raise ValueError("Symbol must not be empty.")
        if not isinstance(timeframe, Timeframe):
            raise ValueError("Timeframe must be a Timeframe.")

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

    @staticmethod
    def _drop_backfill_state(connection: sqlite3.Connection) -> None:
        connection.execute("DROP TABLE IF EXISTS market_data_backfills")

    @staticmethod
    def _create_sync_runs(connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS market_data_sync_runs (
                run_id TEXT PRIMARY KEY,
                source_id TEXT NOT NULL,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                from_utc TEXT NOT NULL,
                to_utc TEXT NOT NULL,
                started_at_utc TEXT NOT NULL,
                completed_at_utc TEXT NOT NULL,
                bars_received INTEGER NOT NULL CHECK (bars_received >= 0),
                bars_stored INTEGER NOT NULL CHECK (bars_stored >= 0),
                expected_candle_count INTEGER,
                missing_candle_count INTEGER,
                unexpected_candle_count INTEGER,
                quality_status TEXT NOT NULL,
                calendar_timezone TEXT,
                calendar_fingerprint TEXT,
                missing_candle_samples TEXT NOT NULL,
                unexpected_candle_samples TEXT NOT NULL,
                reasons TEXT NOT NULL
            )
            """
        )

    def record_sync_manifest(self, manifest: MarketDataSyncManifest) -> None:
        if not isinstance(manifest, MarketDataSyncManifest):
            raise ValueError("Only MarketDataSyncManifest values can be persisted.")
        if not manifest.run_id.strip() or not manifest.source_id.strip():
            raise ValueError("Sync run ID and source ID must not be empty.")
        self._validate_series(manifest.symbol, manifest.timeframe)
        from_utc = _normalize_utc(manifest.from_utc, "from_utc")
        to_utc = _normalize_utc(manifest.to_utc, "to_utc")
        started_at = _normalize_utc(manifest.started_at_utc, "started_at_utc")
        completed_at = _normalize_utc(
            manifest.completed_at_utc,
            "completed_at_utc",
        )
        if from_utc > to_utc:
            raise ValueError("from_utc must be earlier than or equal to to_utc.")
        if started_at > completed_at:
            raise ValueError("started_at_utc must not be later than completed_at_utc.")
        if not manifest.quality_status.strip():
            raise ValueError("quality_status must not be empty.")
        counts = (
            manifest.bars_received,
            manifest.bars_stored,
            manifest.expected_candle_count,
            manifest.missing_candle_count,
            manifest.unexpected_candle_count,
        )
        if any(value is not None and value < 0 for value in counts):
            raise ValueError("Sync manifest candle counts must be non-negative.")
        missing_samples = tuple(
            _normalize_utc(value, "missing candle sample")
            for value in manifest.missing_candle_samples
        )
        unexpected_samples = tuple(
            _normalize_utc(value, "unexpected candle sample")
            for value in manifest.unexpected_candle_samples
        )
        if any(not isinstance(reason, str) for reason in manifest.reasons):
            raise ValueError("Sync manifest reasons must be strings.")
        with self.database.transaction() as connection:
            if manifest.quality_status == "RUNNING":
                connection.execute(
                    """
                    UPDATE market_data_sync_runs
                    SET quality_status='STALE', reasons=?
                    WHERE symbol=? AND timeframe=? AND quality_status='PASS'
                        AND from_utc<=? AND to_utc>=?
                    """,
                    (
                        json.dumps(
                            [
                                "A newer overlapping sync may change stored candles."
                            ]
                        ),
                        manifest.symbol,
                        manifest.timeframe.value,
                        to_utc.isoformat(),
                        from_utc.isoformat(),
                    ),
                )
            connection.execute(
                """
                INSERT INTO market_data_sync_runs (
                    run_id, source_id, symbol, timeframe, from_utc, to_utc,
                    started_at_utc, completed_at_utc, bars_received, bars_stored,
                    expected_candle_count, missing_candle_count,
                    unexpected_candle_count, quality_status, calendar_timezone,
                    calendar_fingerprint, missing_candle_samples,
                    unexpected_candle_samples, reasons
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    source_id=excluded.source_id,
                    symbol=excluded.symbol,
                    timeframe=excluded.timeframe,
                    from_utc=excluded.from_utc,
                    to_utc=excluded.to_utc,
                    started_at_utc=excluded.started_at_utc,
                    completed_at_utc=excluded.completed_at_utc,
                    bars_received=excluded.bars_received,
                    bars_stored=excluded.bars_stored,
                    expected_candle_count=excluded.expected_candle_count,
                    missing_candle_count=excluded.missing_candle_count,
                    unexpected_candle_count=excluded.unexpected_candle_count,
                    quality_status=excluded.quality_status,
                    calendar_timezone=excluded.calendar_timezone,
                    calendar_fingerprint=excluded.calendar_fingerprint,
                    missing_candle_samples=excluded.missing_candle_samples,
                    unexpected_candle_samples=excluded.unexpected_candle_samples,
                    reasons=excluded.reasons
                """,
                (
                    manifest.run_id,
                    manifest.source_id,
                    manifest.symbol,
                    manifest.timeframe.value,
                    from_utc.isoformat(),
                    to_utc.isoformat(),
                    started_at.isoformat(),
                    completed_at.isoformat(),
                    manifest.bars_received,
                    manifest.bars_stored,
                    manifest.expected_candle_count,
                    manifest.missing_candle_count,
                    manifest.unexpected_candle_count,
                    manifest.quality_status,
                    manifest.calendar_timezone,
                    manifest.calendar_fingerprint,
                    json.dumps(
                        [value.isoformat() for value in missing_samples]
                    ),
                    json.dumps(
                        [value.isoformat() for value in unexpected_samples]
                    ),
                    json.dumps(list(manifest.reasons)),
                ),
            )

    def get_sync_manifest(self, run_id: str) -> MarketDataSyncManifest | None:
        if not run_id.strip():
            raise ValueError("run_id must not be empty.")
        with self.database.session() as connection:
            row = connection.execute(
                "SELECT * FROM market_data_sync_runs WHERE run_id=?",
                (run_id,),
            ).fetchone()
        if row is None:
            return None
        try:
            return MarketDataSyncManifest(
                run_id=str(row["run_id"]),
                source_id=str(row["source_id"]),
                symbol=str(row["symbol"]),
                timeframe=Timeframe(str(row["timeframe"])),
                from_utc=datetime.fromisoformat(str(row["from_utc"])),
                to_utc=datetime.fromisoformat(str(row["to_utc"])),
                started_at_utc=datetime.fromisoformat(str(row["started_at_utc"])),
                completed_at_utc=datetime.fromisoformat(
                    str(row["completed_at_utc"])
                ),
                bars_received=int(row["bars_received"]),
                bars_stored=int(row["bars_stored"]),
                expected_candle_count=(
                    None
                    if row["expected_candle_count"] is None
                    else int(row["expected_candle_count"])
                ),
                missing_candle_count=(
                    None
                    if row["missing_candle_count"] is None
                    else int(row["missing_candle_count"])
                ),
                unexpected_candle_count=(
                    None
                    if row["unexpected_candle_count"] is None
                    else int(row["unexpected_candle_count"])
                ),
                quality_status=str(row["quality_status"]),
                calendar_timezone=(
                    None
                    if row["calendar_timezone"] is None
                    else str(row["calendar_timezone"])
                ),
                calendar_fingerprint=(
                    None
                    if row["calendar_fingerprint"] is None
                    else str(row["calendar_fingerprint"])
                ),
                missing_candle_samples=tuple(
                    _normalize_utc(
                        datetime.fromisoformat(value),
                        "missing candle sample",
                    )
                    for value in _read_json_string_list(
                        row["missing_candle_samples"],
                        "missing_candle_samples",
                    )
                ),
                unexpected_candle_samples=tuple(
                    _normalize_utc(
                        datetime.fromisoformat(value),
                        "unexpected candle sample",
                    )
                    for value in _read_json_string_list(
                        row["unexpected_candle_samples"],
                        "unexpected_candle_samples",
                    )
                ),
                reasons=tuple(
                    _read_json_string_list(row["reasons"], "reasons")
                ),
            )
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            raise PersistenceError("Stored market-data sync manifest is invalid.") from error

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

    def get_verified_sync_manifest(
        self,
        source_id: str,
        symbol: str,
        timeframe: Timeframe,
        from_utc: datetime,
        to_utc: datetime,
    ) -> MarketDataSyncManifest | None:
        if not source_id.strip():
            raise ValueError("source_id must not be empty.")
        self._validate_series(symbol, timeframe)
        start = _normalize_utc(from_utc, "from_utc")
        end = _normalize_utc(to_utc, "to_utc")
        if start > end:
            raise ValueError("from_utc must be earlier than or equal to to_utc.")
        with self.database.session() as connection:
            row = connection.execute(
                """
                SELECT run_id, source_id, quality_status
                FROM market_data_sync_runs
                WHERE symbol=? AND timeframe=? AND from_utc=? AND to_utc=?
                ORDER BY started_at_utc DESC, rowid DESC
                LIMIT 1
                """,
                (
                    symbol,
                    timeframe.value,
                    start.isoformat(),
                    end.isoformat(),
                ),
            ).fetchone()
        if (
            row is None
            or row["quality_status"] != "PASS"
            or row["source_id"] != source_id
        ):
            return None
        return self.get_sync_manifest(str(row["run_id"]))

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

    def close(self) -> None:
        if self._owns_database:
            self.database.close()


def _normalize_utc(value: datetime, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware.")
    return ensure_utc(value)


def _read_json_string_list(value: object, name: str) -> list[str]:
    try:
        decoded = json.loads(str(value))
    except (TypeError, ValueError) as error:
        raise ValueError(f"Stored {name} is not valid JSON.") from error
    if not isinstance(decoded, list) or any(
        not isinstance(item, str) for item in decoded
    ):
        raise ValueError(f"Stored {name} must be a JSON string list.")
    return decoded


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
