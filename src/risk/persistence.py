from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from enum import Enum
import json
from pathlib import Path
import sqlite3
from typing import Iterator, Optional
from uuid import uuid4

from src.core.adapters.base import ClosedPositionSummary, TradeIntent
from .models import RiskConfig, RiskDecision
from time_service import ensure_utc, utc_date_key


class RiskPersistence:
    """Durable storage for risk state, decisions, and execution outcomes."""

    def __init__(self, database_path: str | Path) -> None:
        self.path = Path(database_path)
        if str(database_path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)

        self._connection = sqlite3.connect(str(database_path), timeout=30.0)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.execute("PRAGMA synchronous=FULL")
        self._connection.execute("PRAGMA foreign_keys=ON")
        self._initialize_schema()

    def _initialize_schema(self) -> None:
        version = int(self._connection.execute("PRAGMA user_version").fetchone()[0])
        if version > 1:
            raise RuntimeError(f"Risk database schema version {version} is newer than supported.")

        with self._transaction() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS risk_state (
                    account_key TEXT NOT NULL,
                    magic INTEGER NOT NULL,
                    utc_date TEXT NOT NULL,
                    day_start_equity REAL NOT NULL,
                    peak_equity REAL NOT NULL,
                    open_risk_pct REAL NOT NULL DEFAULT 0,
                    consecutive_losses INTEGER NOT NULL DEFAULT 0,
                    history_watermark_msc INTEGER,
                    updated_at_utc TEXT NOT NULL,
                    PRIMARY KEY (account_key, magic)
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS closed_positions (
                    account_key TEXT NOT NULL,
                    magic INTEGER NOT NULL,
                    position_id INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    net_pnl REAL NOT NULL,
                    close_time_msc INTEGER NOT NULL,
                    PRIMARY KEY (account_key, magic, position_id)
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_closed_positions_latest "
                "ON closed_positions(account_key, magic, close_time_msc DESC, position_id DESC)"
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS risk_decisions (
                    decision_id TEXT PRIMARY KEY,
                    created_at_utc TEXT NOT NULL,
                    account_key TEXT NOT NULL,
                    magic INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    strategy_name TEXT NOT NULL,
                    entry_price REAL NOT NULL,
                    stop_loss REAL NOT NULL,
                    take_profit REAL,
                    allowed INTEGER NOT NULL,
                    lot REAL NOT NULL,
                    reason TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    snapshot_json TEXT
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS execution_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    decision_id TEXT NOT NULL,
                    created_at_utc TEXT NOT NULL,
                    status TEXT NOT NULL,
                    ticket INTEGER,
                    retcode INTEGER,
                    fill_price REAL,
                    message TEXT,
                    FOREIGN KEY (decision_id) REFERENCES risk_decisions(decision_id)
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_risk_decisions_created "
                "ON risk_decisions(created_at_utc)"
            )
            connection.execute("PRAGMA user_version=1")

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            yield self._connection
        except BaseException:
            self._connection.rollback()
            raise
        else:
            self._connection.commit()

    def import_legacy_account_state(
        self,
        state_path: str | Path,
        account_key: str,
        magic: int,
    ) -> bool:
        path = Path(state_path)
        existing = self._connection.execute(
            "SELECT 1 FROM risk_state WHERE account_key=? AND magic=?",
            (account_key, int(magic)),
        ).fetchone()
        if existing is not None or not path.exists():
            return False

        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"Legacy account state must be a JSON object: {path}")

        now_utc = datetime.now(timezone.utc)
        values = (
            account_key,
            int(magic),
            str(raw.get("utc_date", utc_date_key(now_utc))),
            float(raw.get("day_start_equity", 0.0)),
            float(raw.get("peak_equity", 0.0)),
            max(0.0, float(raw.get("open_risk_pct", 0.0))),
            max(0, int(raw.get("consecutive_losses", 0))),
            now_utc.isoformat(),
        )
        with self._transaction() as connection:
            existing = connection.execute(
                "SELECT 1 FROM risk_state WHERE account_key=? AND magic=?",
                (account_key, int(magic)),
            ).fetchone()
            if existing is not None:
                return False
            connection.execute(
                """
                INSERT INTO risk_state (
                    account_key, magic, utc_date, day_start_equity, peak_equity,
                    open_risk_pct, consecutive_losses, updated_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                values,
            )
        return True

    def sync_equity(
        self,
        account_key: str,
        magic: int,
        equity: float,
        open_risk_pct: float,
        now_utc: datetime,
    ) -> tuple[float, float]:
        """Sync equity and reset the daily baseline on the first sample of a UTC date."""
        evaluated_at = ensure_utc(now_utc)
        utc_date = utc_date_key(evaluated_at)
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT * FROM risk_state WHERE account_key=? AND magic=?",
                (account_key, int(magic)),
            ).fetchone()
            if row is None:
                connection.execute(
                    """
                    INSERT INTO risk_state (
                        account_key, magic, utc_date, day_start_equity, peak_equity,
                        open_risk_pct, updated_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        account_key,
                        int(magic),
                        utc_date,
                        float(equity),
                        float(equity),
                        max(0.0, float(open_risk_pct)),
                        evaluated_at.isoformat(),
                    ),
                )
                return float(equity), float(equity)

            day_start_equity = (
                float(equity)
                if str(row["utc_date"]) != utc_date
                else float(row["day_start_equity"])
            )
            peak_equity = max(float(row["peak_equity"]), float(equity))
            connection.execute(
                """
                UPDATE risk_state
                SET utc_date=?, day_start_equity=?, peak_equity=?, open_risk_pct=?,
                    updated_at_utc=?
                WHERE account_key=? AND magic=?
                """,
                (
                    utc_date,
                    day_start_equity,
                    peak_equity,
                    max(0.0, float(open_risk_pct)),
                    evaluated_at.isoformat(),
                    account_key,
                    int(magic),
                ),
            )
        return day_start_equity, peak_equity

    def get_history_watermark_msc(self, account_key: str, magic: int) -> Optional[int]:
        row = self._connection.execute(
            "SELECT history_watermark_msc FROM risk_state WHERE account_key=? AND magic=?",
            (account_key, int(magic)),
        ).fetchone()
        if row is None or row["history_watermark_msc"] is None:
            return None
        return int(row["history_watermark_msc"])

    def get_unreconciled_execution_tickets(
        self,
        account_key: str,
        magic: int,
        symbol: Optional[str],
        open_position_ids: set[int],
        history_position_ids: set[int],
    ) -> list[Optional[int]]:
        with self._transaction() as connection:
            rows = connection.execute(
                """
                SELECT event.event_id, event.ticket
                FROM risk_decisions AS decision
                JOIN execution_events AS event
                    ON event.decision_id = decision.decision_id
                WHERE decision.account_key=? AND decision.magic=?
                    AND (? IS NULL OR decision.symbol=?)
                    AND event.status IN (
                        'dispatch_started', 'accepted', 'broker_accepted',
                        'execution_unknown', 'position_confirmed'
                    )
                    AND event.event_id = (
                        SELECT MAX(latest.event_id)
                        FROM execution_events AS latest
                        WHERE latest.decision_id = event.decision_id
                    )
                """,
                (account_key, int(magic), symbol, symbol),
            ).fetchall()
            persisted_rows = connection.execute(
                """
                SELECT position_id FROM closed_positions
                WHERE account_key=? AND magic=?
                """,
                (account_key, int(magic)),
            ).fetchall()
            known_ids = (
                open_position_ids
                | history_position_ids
                | {int(row["position_id"]) for row in persisted_rows}
            )
            unresolved: list[Optional[int]] = []
            for row in rows:
                ticket = None if row["ticket"] is None else int(row["ticket"])
                if ticket is None or ticket not in known_ids:
                    unresolved.append(ticket)
                    continue
                connection.execute(
                    """
                    UPDATE execution_events
                    SET status='position_confirmed'
                    WHERE event_id=? AND event_id=(
                        SELECT MAX(latest.event_id)
                        FROM execution_events AS latest
                        WHERE latest.decision_id=execution_events.decision_id
                    )
                    """,
                    (int(row["event_id"]),),
                )
            return unresolved

    def get_closed_position_ids_in_window(
        self,
        account_key: str,
        magic: int,
        from_utc: datetime,
        to_utc: datetime,
    ) -> set[int]:
        from_msc = int(ensure_utc(from_utc).timestamp() * 1000)
        to_msc = int(ensure_utc(to_utc).timestamp() * 1000)
        rows = self._connection.execute(
            """
            SELECT position_id FROM closed_positions
            WHERE account_key=? AND magic=? AND close_time_msc BETWEEN ? AND ?
            """,
            (account_key, int(magic), from_msc, to_msc),
        ).fetchall()
        return {int(row["position_id"]) for row in rows}

    def sync_closed_positions(
        self,
        account_key: str,
        magic: int,
        closed_positions: list[ClosedPositionSummary],
        now_utc: datetime,
        history_synced: bool = True,
    ) -> int:
        evaluated_at = ensure_utc(now_utc)
        watermark_msc = int(evaluated_at.timestamp() * 1000)
        with self._transaction() as connection:
            for position in closed_positions:
                connection.execute(
                    """
                    INSERT INTO closed_positions (
                        account_key, magic, position_id, symbol, net_pnl, close_time_msc
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(account_key, magic, position_id) DO UPDATE SET
                        symbol=excluded.symbol,
                        net_pnl=excluded.net_pnl,
                        close_time_msc=excluded.close_time_msc
                    """,
                    (
                        account_key,
                        int(magic),
                        int(position.position_id),
                        position.symbol,
                        float(position.net_pnl),
                        int(position.close_time_msc),
                    ),
                )

            state = connection.execute(
                "SELECT consecutive_losses, history_watermark_msc FROM risk_state "
                "WHERE account_key=? AND magic=?",
                (account_key, int(magic)),
            ).fetchone()
            if state is None:
                raise RuntimeError("Risk state must be initialized before syncing closed positions.")

            history = connection.execute(
                """
                SELECT net_pnl FROM closed_positions
                WHERE account_key=? AND magic=?
                ORDER BY close_time_msc DESC, position_id DESC
                """,
                (account_key, int(magic)),
            )
            streak = 0
            has_history = False
            for item in history:
                has_history = True
                if float(item["net_pnl"]) < 0:
                    streak += 1
                else:
                    break
            if not has_history:
                streak = int(state["consecutive_losses"])

            old_watermark = state["history_watermark_msc"]
            watermark = (
                max(watermark_msc, int(old_watermark or 0))
                if history_synced
                else old_watermark
            )
            connection.execute(
                """
                UPDATE risk_state
                SET consecutive_losses=?, history_watermark_msc=?, updated_at_utc=?
                WHERE account_key=? AND magic=?
                """,
                (
                    streak,
                    watermark,
                    evaluated_at.isoformat(),
                    account_key,
                    int(magic),
                ),
            )
        return streak

    def record_decision(
        self,
        account_key: str,
        magic: int,
        intent: TradeIntent,
        decision: RiskDecision,
        config: RiskConfig,
    ) -> str:
        decision_id = uuid4().hex
        snapshot_json = (
            self._to_json(decision.snapshot) if decision.snapshot is not None else None
        )
        with self._transaction() as connection:
            connection.execute(
                """
                INSERT INTO risk_decisions (
                    decision_id, created_at_utc, account_key, magic, symbol, side,
                    strategy_name, entry_price, stop_loss, take_profit, allowed, lot,
                    reason, config_json, snapshot_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    decision_id,
                    ensure_utc(decision.evaluated_at_utc).isoformat(),
                    account_key,
                    int(magic),
                    intent.symbol,
                    intent.side.value,
                    intent.strategy_name,
                    float(intent.entry_price),
                    float(intent.stop_loss),
                    (
                        float(intent.take_profit)
                        if intent.take_profit is not None
                        else None
                    ),
                    int(decision.allowed),
                    float(decision.lot),
                    decision.reason,
                    self._to_json(config),
                    snapshot_json,
                ),
            )
        return decision_id

    def record_execution_event(
        self,
        decision_id: str,
        status: str,
        *,
        ticket: Optional[int] = None,
        retcode: Optional[int] = None,
        fill_price: Optional[float] = None,
        message: Optional[str] = None,
    ) -> None:
        with self._transaction() as connection:
            connection.execute(
                """
                INSERT INTO execution_events (
                    decision_id, created_at_utc, status, ticket, retcode, fill_price, message
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    decision_id,
                    datetime.now(timezone.utc).isoformat(),
                    status,
                    ticket,
                    retcode,
                    fill_price,
                    message,
                ),
            )

    def start_order_submission_if_clear(
        self,
        account_key: str,
        magic: int,
        symbol: str,
        decision_id: str,
        message: str,
    ) -> bool:
        with self._transaction() as connection:
            row = connection.execute(
                """
                SELECT 1
                FROM risk_decisions AS decision
                JOIN execution_events AS event
                    ON event.decision_id = decision.decision_id
                WHERE decision.account_key=? AND decision.magic=? AND decision.symbol=?
                    AND event.status IN (
                        'dispatch_started', 'accepted', 'broker_accepted',
                        'execution_unknown'
                    )
                    AND event.event_id = (
                        SELECT MAX(latest.event_id)
                        FROM execution_events AS latest
                        WHERE latest.decision_id = event.decision_id
                    )
                LIMIT 1
                """,
                (account_key, int(magic), symbol),
            ).fetchone()
            if row is not None:
                return False

            connection.execute(
                """
                INSERT INTO execution_events (
                    decision_id, created_at_utc, status, message
                ) VALUES (?, ?, 'dispatch_started', ?)
                """,
                (decision_id, datetime.now(timezone.utc).isoformat(), message),
            )
        return True

    @staticmethod
    def _to_json(value: object) -> str:
        return json.dumps(value, default=RiskPersistence._json_default, sort_keys=True)

    @staticmethod
    def _json_default(value: object) -> object:
        if isinstance(value, datetime):
            return ensure_utc(value).isoformat()
        if isinstance(value, Enum):
            return value.value
        if is_dataclass(value) and not isinstance(value, type):
            return asdict(value)
        raise TypeError(f"Cannot serialize {type(value).__name__} to JSON.")

    def close(self) -> None:
        self._connection.close()
