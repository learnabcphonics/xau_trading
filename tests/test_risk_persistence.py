from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import json
import logging
import sqlite3
from unittest.mock import Mock

import pytest

from src.execution import (
    AccountTradeMode,
    AccountTradingInfo,
    ClosedPositionSummary,
    ExecutionConfig,
    OpenPositionInfo,
    OrderExecutionResult,
    OrderSide,
    TradeIntent,
)
from main import run_once, run_sync_only
from src.core.config.manager import ApplicationConfig, ConfigManager
from src.core.config.settings import AppSettings
from src.core.time import SimulationClock
from src.market_data import MarketDataConfig, SymbolInfo
from src.risk.guard import RiskGuard
from src.risk.models import AccountRiskSnapshot, RiskDecision
from src.risk.repositories import RiskRepository as RiskPersistence
from tests.risk_config_helpers import make_test_risk_config


def _make_application_config(
    settings: AppSettings,
    *,
    symbol: str = "XAUUSD.f",
    price_digits: int | None = 2,
    magic_number: int = 12345,
    allow_live_trading: bool = False,
) -> ApplicationConfig:
    return ApplicationConfig(
        app_settings=settings,
        risk_config=make_test_risk_config(),
        execution_config=ExecutionConfig(
            allow_live_trading=allow_live_trading,
            magic_number=magic_number,
        ),
        market_data_config=MarketDataConfig(
            symbol=symbol,
            price_digits=price_digits,
        ),
    )


def test_allow_live_trading_is_opt_in(monkeypatch):
    monkeypatch.setenv("ALLOW_LIVE_TRADING", "false")
    assert ConfigManager().load().execution_config.allow_live_trading is False

    monkeypatch.setenv("ALLOW_LIVE_TRADING", "true")
    assert ConfigManager().load().execution_config.allow_live_trading is True


def test_config_manager_requires_symbol_when_no_source_provides_it(monkeypatch):
    monkeypatch.delenv("SYMBOL", raising=False)

    with pytest.raises(ValueError, match="SYMBOL phải được cấu hình"):
        ConfigManager(config_dir="missing-config", environ={}).load()


def test_risk_repository_migrates_legacy_schema_without_losing_data(tmp_path):
    database_path = tmp_path / "legacy-risk.sqlite3"
    legacy_connection = sqlite3.connect(database_path)
    legacy_connection.executescript(
        """
        CREATE TABLE risk_state (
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
        );
        INSERT INTO risk_state (
            account_key, magic, utc_date, day_start_equity, peak_equity,
            open_risk_pct, consecutive_losses, history_watermark_msc, updated_at_utc
        ) VALUES (
            'demo:123', 12345, '2026-12-17', 1000, 1100, 0, 2, 123456,
            '2026-12-17T00:00:00+00:00'
        );
        PRAGMA user_version=1;
        """
    )
    legacy_connection.close()

    repository = RiskPersistence(database_path)
    with repository.database.session() as connection:
        state = connection.execute(
            "SELECT day_start_equity, peak_equity, history_watermark_msc "
            "FROM risk_state WHERE account_key=? AND magic=?",
            ("demo:123", 12345),
        ).fetchone()
        migration = connection.execute(
            "SELECT version FROM core_schema_migrations WHERE namespace='risk'"
        ).fetchone()

    assert tuple(state) == (1000.0, 1100.0, 123456)
    assert migration["version"] == 1
    repository.close()


def test_market_data_config_uses_symbol_from_environment(monkeypatch):
    monkeypatch.setenv("SYMBOL", "XAUUSD.f")

    assert ConfigManager().load().market_data_config.symbol == "XAUUSD.f"


def _closed_position(position_id: int, net_pnl: float, hour: int) -> ClosedPositionSummary:
    closed_at = datetime(2026, 12, 17, hour, tzinfo=timezone.utc)
    return ClosedPositionSummary(
        position_id=position_id,
        symbol="XAUUSD.f",
        magic=12345,
        net_pnl=net_pnl,
        close_time_msc=int(closed_at.timestamp() * 1000),
    )


def test_persistent_loss_streak_survives_restart_and_resets_on_non_loss(tmp_path):
    database_path = tmp_path / "risk.sqlite3"
    now = datetime(2026, 12, 17, 5, tzinfo=timezone.utc)
    first_store = RiskPersistence(database_path)
    first_store.sync_equity("demo:123", 12345, 1000.0, 0.0, now)

    streak = first_store.sync_closed_positions(
        "demo:123",
        12345,
        [
            _closed_position(1, -2.0, 1),
            _closed_position(2, -3.0, 2),
        ],
        now,
    )
    assert streak == 2
    first_store.close()

    restarted_store = RiskPersistence(database_path)
    assert (
        restarted_store.sync_closed_positions("demo:123", 12345, [], now)
        == 2
    )

    reset_streak = restarted_store.sync_closed_positions(
        "demo:123",
        12345,
        [_closed_position(3, 0.0, 3)],
        now,
    )
    assert reset_streak == 0
    restarted_store.close()


def test_history_sync_reconciles_existing_position_values(tmp_path):
    store = RiskPersistence(tmp_path / "risk.sqlite3")
    now = datetime(2026, 12, 17, 5, tzinfo=timezone.utc)
    store.sync_equity("demo:123", 12345, 1000.0, 0.0, now)
    store.sync_closed_positions(
        "demo:123",
        12345,
        [_closed_position(1, -2.0, 1)],
        now,
    )

    corrected = ClosedPositionSummary(
        position_id=1,
        symbol="XAUUSD.f",
        magic=12345,
        net_pnl=-3.0,
        close_time_msc=int(datetime(2026, 12, 17, 1, 5, tzinfo=timezone.utc).timestamp() * 1000),
    )
    store.sync_closed_positions("demo:123", 12345, [corrected], now)

    with store.database.session() as connection:
        row = connection.execute(
            """
            SELECT symbol, net_pnl, close_time_msc
            FROM closed_positions
            WHERE account_key=? AND magic=? AND position_id=?
            """,
            ("demo:123", 12345, 1),
        ).fetchone()
    assert row["symbol"] == "XAUUSD.f"
    assert row["net_pnl"] == pytest.approx(-3.0)
    assert row["close_time_msc"] == corrected.close_time_msc
    store.close()


def test_risk_guard_persists_decision_and_execution_event(tmp_path):
    now = datetime(2026, 12, 17, 5, tzinfo=timezone.utc)
    clock = SimulationClock(now)
    store = RiskPersistence(tmp_path / "risk.sqlite3", clock=clock)
    config = make_test_risk_config()
    guard = RiskGuard(
        config=config,
        persistence=store,
        account_key="demo:123",
        magic=12345,
        margin_calculator=lambda intent, lot: (
            1.0 if intent.symbol and lot > 0 else 0.0
        ),
        clock=clock,
    )
    snapshot = AccountRiskSnapshot(
        evaluated_at_utc=now,
        day_start_utc=datetime(2026, 12, 17, tzinfo=timezone.utc),
        balance=1000.0,
        equity=1000.0,
        free_margin=1000.0,
        open_positions_count=0,
        symbol_open_positions_count=0,
        open_risk_amount=0.0,
        open_risk_pct=0.0,
        realized_pnl=0.0,
        unrealized_pnl=0.0,
        day_start_equity=1000.0,
        consecutive_losses=config.max_consecutive_losses,
    )
    intent = TradeIntent(
        symbol="XAUUSD.f",
        side=OrderSide.BUY,
        entry_price=100.0,
        stop_loss=99.0,
        strategy_name="persistence_test",
    )
    spec = SymbolInfo(
        symbol="XAUUSD.f",
        digits=2,
        point=0.01,
        tick_size=0.01,
        tick_value=0.01,
        volume_min=0.01,
        volume_max=10.0,
        volume_step=0.01,
        spread_points=10,
        bid=99.99,
        ask=100.0,
    )

    decision = guard.evaluate_trade(intent, spec, snapshot)
    assert decision.allowed is False
    assert decision.decision_id is not None
    store.record_execution_event(
        decision.decision_id,
        "not_submitted_risk_block",
        message=decision.reason,
    )

    allowed_decision = guard.evaluate_trade(
        intent,
        spec,
        replace(snapshot, consecutive_losses=0),
    )
    assert allowed_decision.allowed is True
    assert allowed_decision.decision_id is not None
    store.record_execution_event(
        allowed_decision.decision_id,
        "accepted",
        ticket=7654321,
        retcode=10009,
        fill_price=100.0,
        message="Order placed.",
    )

    store.close()
    with sqlite3.connect(tmp_path / "risk.sqlite3") as connection:
        row = connection.execute(
            """
            SELECT allowed, reason, symbol, side, strategy_name, config_json, snapshot_json
            FROM risk_decisions WHERE decision_id=?
            """,
            (decision.decision_id,),
        ).fetchone()
        event = connection.execute(
            "SELECT status, message, created_at_utc FROM execution_events "
            "WHERE decision_id=?",
            (decision.decision_id,),
        ).fetchone()
        allowed_row = connection.execute(
            "SELECT allowed, symbol, side, lot FROM risk_decisions WHERE decision_id=?",
            (allowed_decision.decision_id,),
        ).fetchone()
        accepted_event = connection.execute(
            "SELECT status, ticket, retcode, fill_price FROM execution_events "
            "WHERE decision_id=?",
            (allowed_decision.decision_id,),
        ).fetchone()

    assert row is not None
    assert row[:5] == (0, decision.reason, "XAUUSD.f", "BUY", "persistence_test")
    assert json.loads(row[5])["max_consecutive_losses"] == config.max_consecutive_losses
    assert json.loads(row[6])["consecutive_losses"] == config.max_consecutive_losses
    assert event == ("not_submitted_risk_block", decision.reason, now.isoformat())
    assert allowed_row is not None
    assert allowed_row[0:3] == (1, "XAUUSD.f", "BUY")
    assert allowed_row[3] > 0
    assert accepted_event == ("accepted", 7654321, 10009, 100.0)


def test_legacy_accepted_event_blocks_duplicate_order_submission(tmp_path):
    database_path = tmp_path / "risk.sqlite3"
    store = RiskPersistence(database_path)
    now = datetime.now(timezone.utc)
    intent = TradeIntent(
        symbol="XAUUSD.f",
        side=OrderSide.BUY,
        entry_price=100.0,
        stop_loss=99.0,
        strategy_name="legacy_accepted_test",
    )
    decision = RiskDecision(
        allowed=True,
        lot=0.01,
        reason="",
        evaluated_at_utc=now,
    )
    config = make_test_risk_config()
    accepted_decision_id = store.record_decision(
        "demo:123", 12345, intent, decision, config
    )
    store.record_execution_event(
        accepted_decision_id,
        "accepted",
        ticket=7654321,
        retcode=10009,
        fill_price=100.0,
        message="Accepted by an earlier application version.",
    )
    retry_decision_id = store.record_decision(
        "demo:123", 12345, intent, decision, config
    )
    store.close()

    restarted_store = RiskPersistence(database_path)
    assert restarted_store.start_order_submission_if_clear(
        "demo:123",
        12345,
        "XAUUSD.f",
        retry_decision_id,
        "Retry after restart.",
    ) is False
    assert restarted_store.get_unreconciled_execution_tickets(
        account_key="demo:123",
        magic=12345,
        symbol="XAUUSD.f",
        open_position_ids={7654321},
        history_position_ids=set(),
    ) == []
    assert restarted_store.start_order_submission_if_clear(
        "demo:123",
        12345,
        "XAUUSD.f",
        retry_decision_id,
        "A later retry after reconciliation.",
    ) is True
    with restarted_store.database.session() as connection:
        statuses = connection.execute(
            "SELECT status FROM execution_events ORDER BY event_id"
        ).fetchall()
    restarted_store.close()

    assert [row["status"] for row in statuses] == [
        "position_confirmed",
        "dispatch_started",
    ]


def test_legacy_account_state_is_imported_only_once(tmp_path):
    legacy_path = tmp_path / "runtime_state.json"
    legacy_path.write_text(
        json.dumps(
            {
                "utc_date": "2026-12-17",
                "day_start_equity": 900.0,
                "peak_equity": 1100.0,
                "consecutive_losses": 4,
                "open_risk_pct": 1.25,
            }
        ),
        encoding="utf-8",
    )
    store = RiskPersistence(tmp_path / "risk.sqlite3")

    assert store.import_legacy_account_state(legacy_path, "demo:123", 12345) is True
    assert store.import_legacy_account_state(legacy_path, "demo:123", 12345) is False
    store.sync_equity(
        "demo:123",
        12345,
        1000.0,
        0.0,
        datetime(2026, 12, 17, 5, tzinfo=timezone.utc),
    )
    assert store.sync_closed_positions("demo:123", 12345, [], datetime.now(timezone.utc)) == 4
    store.close()


def test_main_run_once_audits_allowed_dry_run_without_sending_order(tmp_path):
    database_path = tmp_path / "risk.sqlite3"
    settings = AppSettings(
        mt5_login=123,
        mt5_password=None,
        mt5_server="demo",
        mt5_path=None,
    )
    connector = Mock()
    connector.get_account_metrics.return_value = (1000.0, 1000.0)
    connector.get_free_margin.return_value = 1000.0
    connector.calculate_required_margin.return_value = 1.0
    connector.get_open_positions.return_value = []
    connector.get_closed_positions_by_magic.return_value = []
    connector.get_symbol_info.return_value = SymbolInfo(
        symbol="XAUUSD.f",
        digits=2,
        point=0.01,
        tick_size=0.01,
        tick_value=0.1,
        volume_min=0.01,
        volume_max=10.0,
        volume_step=0.01,
        spread_points=10,
        bid=3679.80,
        ask=3680.00,
    )

    persistence = RiskPersistence(database_path)
    guard = RiskGuard(
        config=make_test_risk_config(),
        persistence=persistence,
        account_key="demo:123",
        magic=12345,
        margin_calculator=connector.calculate_required_margin,
    )

    run_once(
        application_config=_make_application_config(settings),
        connector=connector,
        guard=guard,
        persistence=persistence,
        logger=logging.getLogger("test-risk-run-once"),
        dry_run=True,
    )
    persistence.close()

    with sqlite3.connect(database_path) as connection:
        decision = connection.execute(
            "SELECT allowed FROM risk_decisions"
        ).fetchone()
        execution = connection.execute(
            "SELECT status FROM execution_events"
        ).fetchone()

    assert decision == (1,)
    assert execution == ("dry_run",)
    connector.send_market_order.assert_not_called()


def test_sync_only_loop_updates_risk_state_without_sending_orders(tmp_path):
    settings = AppSettings(
        mt5_login=123,
        mt5_password=None,
        mt5_server="demo",
        mt5_path=None,
    )
    closed_at = datetime.now(timezone.utc)
    closed = ClosedPositionSummary(
        position_id=7654321,
        symbol="XAUUSD.f",
        magic=12345,
        net_pnl=-1.25,
        close_time_msc=int(closed_at.timestamp() * 1000),
    )
    connector = Mock()
    connector.get_account_metrics.return_value = (1000.0, 998.75)
    connector.get_free_margin.return_value = 900.0
    connector.get_open_positions.return_value = []
    connector.get_closed_positions_by_magic.return_value = [closed]
    connector.get_account_trading_info.return_value = AccountTradingInfo(
        login=123,
        server="demo",
        trade_mode=AccountTradeMode.DEMO,
    )

    persistence = RiskPersistence(tmp_path / "risk.sqlite3")
    guard = RiskGuard(
        config=make_test_risk_config(),
        persistence=persistence,
        account_key="demo:123",
        magic=12345,
    )
    run_sync_only(
        application_config=_make_application_config(settings),
        connector=connector,
        guard=guard,
        logger=logging.getLogger("test-sync-only"),
        poll_seconds=0,
        max_cycles=2,
    )

    with sqlite3.connect(tmp_path / "risk.sqlite3") as connection:
        rows = connection.execute(
            "SELECT position_id, net_pnl FROM closed_positions"
        ).fetchall()
    persistence.close()

    assert connector.get_account_trading_info.call_count == 2
    assert connector.get_closed_positions_by_magic.call_count == 2
    assert rows == [(7654321, -1.25)]
    connector.send_market_order.assert_not_called()


@pytest.mark.parametrize("failure_point", ["account", "snapshot"])
def test_sync_only_retries_transient_mt5_errors(
    tmp_path,
    caplog,
    failure_point: str,
):
    settings = AppSettings(
        mt5_login=123,
        mt5_password=None,
        mt5_server="demo",
        mt5_path=None,
    )
    account_info = AccountTradingInfo(
        login=123,
        server="demo",
        trade_mode=AccountTradeMode.DEMO,
    )
    connector = Mock()
    connector.get_account_metrics.return_value = (1000.0, 1000.0)
    connector.get_free_margin.return_value = 900.0
    connector.get_open_positions.return_value = []
    connector.get_closed_positions_by_magic.return_value = []
    connector.get_account_trading_info.side_effect = [account_info, account_info]

    if failure_point == "account":
        connector.get_account_trading_info.side_effect = [
            RuntimeError("temporary account read failure"),
            account_info,
        ]
    else:
        connector.get_closed_positions_by_magic.side_effect = [
            RuntimeError("temporary history read failure"),
            [],
        ]

    persistence = RiskPersistence(tmp_path / f"{failure_point}.sqlite3")
    guard = RiskGuard(
        config=make_test_risk_config(),
        persistence=persistence,
        account_key="demo:123",
        magic=12345,
    )
    run_sync_only(
        application_config=_make_application_config(settings),
        connector=connector,
        guard=guard,
        logger=logging.getLogger("test-sync-only-retry"),
        poll_seconds=0,
        max_cycles=2,
    )
    persistence.close()

    assert connector.get_account_trading_info.call_count == 2
    assert connector.send_market_order.call_count == 0
    assert "retrying next cycle" in caplog.text
    if failure_point == "account":
        assert connector.get_closed_positions_by_magic.call_count == 1
    else:
        assert connector.get_closed_positions_by_magic.call_count == 2


@pytest.mark.parametrize(
    ("trade_mode", "allow_live_trading", "account_login", "account_server", "expected_send"),
    [
        (AccountTradeMode.DEMO, False, 123, "demo", True),
        (AccountTradeMode.REAL, False, 123, "demo", False),
        (AccountTradeMode.REAL, True, 123, "demo", True),
        (AccountTradeMode.REAL, True, 999, "demo", False),
        (AccountTradeMode.REAL, True, 123, "other-server", False),
        (AccountTradeMode.CONTEST, True, 123, "demo", False),
        (AccountTradeMode.UNKNOWN, True, 123, "demo", False),
    ],
)
def test_run_once_requires_live_opt_in_and_verified_account(
    tmp_path,
    trade_mode: AccountTradeMode,
    allow_live_trading: bool,
    account_login: int,
    account_server: str,
    expected_send: bool,
):
    settings = AppSettings(
        mt5_login=123,
        mt5_password="configured",
        mt5_server="demo",
        mt5_path=None,
    )
    connector = Mock()
    connector.get_account_metrics.return_value = (1000.0, 1000.0)
    connector.get_free_margin.return_value = 1000.0
    connector.calculate_required_margin.return_value = 1.0
    connector.get_open_positions.side_effect = [
        [],
        [
            OpenPositionInfo(
                ticket=1,
                position_id=1,
                symbol="XAUUSD.f",
                side=OrderSide.BUY,
                volume=0.01,
                price_open=3680.0,
                sl=3678.0,
                tp=3684.0,
                magic=12345,
                comment="test",
            )
        ],
    ]
    connector.get_closed_positions_by_magic.return_value = []
    connector.get_account_trading_info.return_value = AccountTradingInfo(
        login=account_login,
        server=account_server,
        trade_mode=trade_mode,
    )
    connector.get_symbol_info.return_value = SymbolInfo(
        symbol="XAUUSD.f",
        digits=2,
        point=0.01,
        tick_size=0.01,
        tick_value=0.1,
        volume_min=0.01,
        volume_max=10.0,
        volume_step=0.01,
        spread_points=10,
        bid=3679.80,
        ask=3680.00,
    )
    connector.send_market_order.return_value = OrderExecutionResult(
        success=True,
        ticket=1,
        fill_price=3680.0,
        retcode=10009,
        message="Request executed",
    )

    persistence = RiskPersistence(tmp_path / "risk.sqlite3")
    guard = RiskGuard(
        config=make_test_risk_config(),
        persistence=persistence,
        account_key="demo:123",
        magic=12345,
        margin_calculator=connector.calculate_required_margin,
    )

    run_once(
        application_config=_make_application_config(
            settings,
            allow_live_trading=allow_live_trading,
        ),
        connector=connector,
        guard=guard,
        persistence=persistence,
        logger=logging.getLogger("test-live-account-guard"),
        dry_run=False,
    )
    persistence.close()

    assert connector.send_market_order.called is expected_send
    with sqlite3.connect(tmp_path / "risk.sqlite3") as connection:
        event = connection.execute(
            "SELECT status FROM execution_events ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
    assert event == (("position_confirmed",) if expected_send else ("account_guard_blocked",))


def test_run_once_blocks_when_history_is_not_synced(tmp_path):
    settings = AppSettings(
        mt5_login=123,
        mt5_password=None,
        mt5_server="demo",
        mt5_path=None,
    )
    connector = Mock()
    connector.get_account_metrics.return_value = (1000.0, 1000.0)
    connector.get_free_margin.return_value = 1000.0
    connector.calculate_required_margin.return_value = 1.0
    connector.get_open_positions.return_value = []
    connector.get_closed_positions_by_magic.return_value = []
    connector.get_account_trading_info.return_value = AccountTradingInfo(
        login=123,
        server="demo",
        trade_mode=AccountTradeMode.DEMO,
    )
    connector.get_symbol_info.return_value = SymbolInfo(
        symbol="XAUUSD.f",
        digits=2,
        point=0.01,
        tick_size=0.01,
        tick_value=0.1,
        volume_min=0.01,
        volume_max=10.0,
        volume_step=0.01,
        spread_points=10,
        bid=3679.80,
        ask=3680.00,
    )
    persistence = RiskPersistence(tmp_path / "risk.sqlite3")
    guard = RiskGuard(
        config=make_test_risk_config(block_when_history_unsynced=True),
        persistence=persistence,
        account_key="demo:123",
        magic=12345,
        margin_calculator=connector.calculate_required_margin,
    )

    run_once(
        application_config=_make_application_config(settings),
        connector=connector,
        guard=guard,
        persistence=persistence,
        logger=logging.getLogger("test-history-unsynced"),
        dry_run=False,
    )
    persistence.close()

    with sqlite3.connect(tmp_path / "risk.sqlite3") as connection:
        decision = connection.execute(
            "SELECT allowed, reason FROM risk_decisions"
        ).fetchone()
    assert decision is not None
    assert decision[0] == 0
    assert "lịch sử lệnh đóng chưa đồng bộ" in decision[1].lower()
    connector.send_market_order.assert_not_called()


@pytest.mark.parametrize("failure_point", ["account", "history"])
def test_run_once_does_not_send_when_mt5_state_cannot_be_read(
    tmp_path,
    failure_point: str,
):
    settings = AppSettings(
        mt5_login=123,
        mt5_password=None,
        mt5_server="demo",
        mt5_path=None,
    )
    connector = Mock()
    connector.get_account_metrics.return_value = (1000.0, 1000.0)
    connector.get_free_margin.return_value = 1000.0
    connector.calculate_required_margin.return_value = 1.0
    connector.get_open_positions.return_value = []
    connector.get_closed_positions_by_magic.return_value = []
    connector.get_symbol_info.return_value = SymbolInfo(
        symbol="XAUUSD.f",
        digits=2,
        point=0.01,
        tick_size=0.01,
        tick_value=0.1,
        volume_min=0.01,
        volume_max=10.0,
        volume_step=0.01,
        spread_points=10,
        bid=3679.80,
        ask=3680.00,
    )
    if failure_point == "account":
        connector.get_account_metrics.side_effect = RuntimeError("MT5 disconnected")
    else:
        connector.get_closed_positions_by_magic.side_effect = RuntimeError(
            "MT5 history unavailable"
        )

    persistence = RiskPersistence(tmp_path / f"{failure_point}.sqlite3")
    guard = RiskGuard(
        config=make_test_risk_config(),
        persistence=persistence,
        account_key="demo:123",
        magic=12345,
        margin_calculator=connector.calculate_required_margin,
    )

    with pytest.raises(RuntimeError):
        run_once(
            application_config=_make_application_config(settings),
            connector=connector,
            guard=guard,
            persistence=persistence,
            logger=logging.getLogger("test-mt5-state-unavailable"),
            dry_run=False,
        )
    persistence.close()

    connector.send_market_order.assert_not_called()


@pytest.mark.parametrize(
    ("outcome", "expected_events"),
    [
        ("exception", ["dispatch_started"]),
        ("no_response", ["dispatch_started", "execution_unknown"]),
        (
            "accepted_but_not_visible",
            ["dispatch_started", "broker_accepted", "execution_unknown"],
        ),
    ],
)
def test_run_once_blocks_retry_after_restart_when_dispatch_outcome_is_unknown(
    tmp_path,
    outcome: str,
    expected_events: list[str],
):
    database_path = tmp_path / "risk.sqlite3"
    settings = AppSettings(
        mt5_login=123,
        mt5_password=None,
        mt5_server="demo",
        mt5_path=None,
    )
    connector = Mock()
    connector.get_account_metrics.return_value = (1000.0, 1000.0)
    connector.get_free_margin.return_value = 1000.0
    connector.calculate_required_margin.return_value = 1.0
    connector.get_open_positions.return_value = []
    connector.get_closed_positions_by_magic.return_value = []
    connector.get_account_trading_info.return_value = AccountTradingInfo(
        login=123,
        server="demo",
        trade_mode=AccountTradeMode.DEMO,
    )
    connector.get_symbol_info.return_value = SymbolInfo(
        symbol="XAUUSD.f",
        digits=2,
        point=0.01,
        tick_size=0.01,
        tick_value=0.1,
        volume_min=0.01,
        volume_max=10.0,
        volume_step=0.01,
        spread_points=10,
        bid=3679.80,
        ask=3680.00,
    )

    first_store = RiskPersistence(database_path)
    first_guard = RiskGuard(
        config=make_test_risk_config(),
        persistence=first_store,
        account_key="demo:123",
        magic=12345,
        margin_calculator=connector.calculate_required_margin,
    )
    if outcome == "exception":
        connector.send_market_order.side_effect = RuntimeError("response lost")
    elif outcome == "no_response":
        connector.send_market_order.return_value = OrderExecutionResult(
            success=False,
            ticket=None,
            fill_price=None,
            retcode=-2,
            message="No response from MT5",
        )
    else:
        connector.send_market_order.return_value = OrderExecutionResult(
            success=True,
            ticket=7654321,
            fill_price=3680.0,
            retcode=10009,
            message="Accepted but not visible",
        )

    if outcome == "exception":
        with pytest.raises(RuntimeError, match="response lost"):
            run_once(
                application_config=_make_application_config(settings),
                connector=connector,
                guard=first_guard,
                persistence=first_store,
                logger=logging.getLogger("test-unknown-dispatch"),
                dry_run=False,
            )
    else:
        run_once(
            application_config=_make_application_config(settings),
            connector=connector,
            guard=first_guard,
            persistence=first_store,
            logger=logging.getLogger("test-unknown-dispatch"),
            dry_run=False,
        )
    first_store.close()

    restarted_store = RiskPersistence(database_path)
    restarted_guard = RiskGuard(
        config=make_test_risk_config(),
        persistence=restarted_store,
        account_key="demo:123",
        magic=12345,
        margin_calculator=connector.calculate_required_margin,
    )
    run_once(
        application_config=_make_application_config(settings),
        connector=connector,
        guard=restarted_guard,
        persistence=restarted_store,
        logger=logging.getLogger("test-restart-duplicate-guard"),
        dry_run=False,
    )
    restarted_store.close()

    assert connector.send_market_order.call_count == 1
    with sqlite3.connect(database_path) as connection:
        events = connection.execute(
            "SELECT status FROM execution_events ORDER BY event_id"
        ).fetchall()
        latest_decision = connection.execute(
            "SELECT allowed, reason FROM risk_decisions ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
    assert events == [(status,) for status in expected_events]
    assert latest_decision[0] == 0
    assert "lịch sử" in latest_decision[1].lower()
