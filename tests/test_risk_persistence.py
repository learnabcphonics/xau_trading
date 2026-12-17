from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import json
import logging
import sqlite3
from unittest.mock import Mock

from config.settings import AppSettings
from connectors.base import ClosedPositionSummary, OrderSide, SymbolInfo, TradeIntent
from main import run_once
from risk.models import AccountRiskSnapshot, RiskConfig
from risk.persistence import RiskPersistence
from risk.guard import RiskGuard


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


def test_risk_guard_persists_decision_and_execution_event(tmp_path):
    store = RiskPersistence(tmp_path / "risk.sqlite3")
    config = RiskConfig()
    guard = RiskGuard(
        config=config,
        persistence=store,
        account_key="demo:123",
        magic=12345,
        margin_calculator=lambda intent, lot: 1.0,
    )
    now = datetime(2026, 12, 17, 5, tzinfo=timezone.utc)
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
            "SELECT status, message FROM execution_events WHERE decision_id=?",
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
    assert event == ("not_submitted_risk_block", decision.reason)
    assert allowed_row is not None
    assert allowed_row[0:3] == (1, "XAUUSD.f", "BUY")
    assert allowed_row[3] > 0
    assert accepted_event == ("accepted", 7654321, 10009, 100.0)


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
        symbol="XAUUSD.f",
        price_digits=2,
        magic_number=12345,
    )
    assert settings.to_risk_config().max_total_open_risk_pct == settings.max_open_risk_pct
    assert settings.to_risk_config().max_drawdown_pct == settings.max_drawdown_pct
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
        config=RiskConfig(),
        persistence=persistence,
        account_key="demo:123",
        magic=12345,
        margin_calculator=connector.calculate_required_margin,
    )

    run_once(
        settings=settings,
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
