from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Optional

import pytest

from src.execution import (
    ClosedPositionSummary,
    OpenPositionInfo,
    OrderSide,
    TradeIntent,
)
from src.core.adapters.mt5_connector import MT5Connector
from src.core.time import SimulationClock
from src.market_data import SymbolInfo
from src.risk.guard import RiskGuard
from src.risk.models import AccountRiskSnapshot, RiskDecision
from src.risk.repositories import RiskRepository as RiskPersistence
from tests.fixtures.risk_config_helpers import make_test_risk_config


def _to_msc(dt_utc: datetime) -> int:
    return int(dt_utc.astimezone(timezone.utc).timestamp() * 1000)


def test_snapshot_base_capital_prefers_equity_and_falls_back_to_balance():
    now = datetime(2026, 12, 17, 4, 0, tzinfo=timezone.utc)
    equity_snapshot = AccountRiskSnapshot(
        evaluated_at_utc=now,
        day_start_utc=now,
        balance=1000.0,
        equity=800.0,
        free_margin=800.0,
        open_positions_count=0,
        symbol_open_positions_count=0,
        open_risk_amount=0.0,
        open_risk_pct=0.0,
        realized_pnl=0.0,
        unrealized_pnl=0.0,
        day_start_equity=1000.0,
    )
    fallback_snapshot = AccountRiskSnapshot(
        evaluated_at_utc=now,
        day_start_utc=now,
        balance=700.0,
        equity=0.0,
        free_margin=700.0,
        open_positions_count=0,
        symbol_open_positions_count=0,
        open_risk_amount=0.0,
        open_risk_pct=0.0,
        realized_pnl=0.0,
        unrealized_pnl=0.0,
        day_start_equity=700.0,
    )

    assert equity_snapshot.base_capital == pytest.approx(800.0)
    assert fallback_snapshot.base_capital == pytest.approx(700.0)


def test_unsynced_empty_history_does_not_advance_persistence_watermark(tmp_path):
    store = RiskPersistence(tmp_path / "risk.sqlite3")
    account_key = "demo:123"
    magic = 12345
    previous_sync = datetime(2026, 12, 17, 4, tzinfo=timezone.utc)
    store.sync_equity(account_key, magic, 1000.0, 0.0, previous_sync)
    store.sync_closed_positions(account_key, magic, [], previous_sync)
    previous_watermark = store.get_history_watermark_msc(account_key, magic)

    guard = RiskGuard(
        config=make_test_risk_config(block_when_history_unsynced=True),
        persistence=store,
        account_key=account_key,
        magic=magic,
    )
    snapshot = guard.build_snapshot(
        connector=FakeMT5ConnectorWithMargin(closed_positions=[]),
        magic=magic,
        symbol="XAUUSD.f",
        now_utc=previous_sync + timedelta(minutes=1),
        expect_closed_positions=True,
    )

    assert snapshot.history_synced is False
    assert store.get_history_watermark_msc(account_key, magic) == previous_watermark
    store.close()


def test_partial_history_missing_accepted_ticket_blocks_and_preserves_watermark(
    tmp_path,
):
    store = RiskPersistence(tmp_path / "risk.sqlite3")
    account_key = "demo:123"
    magic = 12345
    now = datetime(2026, 12, 17, 4, tzinfo=timezone.utc)
    store.sync_equity(account_key, magic, 1000.0, 0.0, now)
    store.sync_closed_positions(account_key, magic, [], now)
    previous_watermark = store.get_history_watermark_msc(account_key, magic)

    prior_intent = TradeIntent(
        symbol="XAUUSD.f",
        side=OrderSide.BUY,
        entry_price=100.0,
        stop_loss=99.0,
        strategy_name="history_reconciliation_test",
    )
    prior_decision_id = store.record_decision(
        account_key,
        magic,
        prior_intent,
        RiskDecision(
            allowed=True,
            lot=0.01,
            reason="allowed",
            evaluated_at_utc=now,
        ),
        make_test_risk_config(),
    )
    store.record_execution_event(
        prior_decision_id,
        "accepted",
        ticket=999,
        message="Prior-version accepted execution.",
    )

    guard = RiskGuard(
        config=make_test_risk_config(block_when_history_unsynced=False),
        persistence=store,
        account_key=account_key,
        magic=magic,
    )
    snapshot = guard.build_snapshot(
        connector=FakeMT5ConnectorWithMargin(
            closed_positions=[
                ClosedPositionSummary(
                    position_id=1,
                    symbol="XAUUSD.f",
                    magic=magic,
                    net_pnl=-1.0,
                    close_time_msc=_to_msc(
                        datetime(2026, 12, 17, 1, tzinfo=timezone.utc)
                    ),
                )
            ]
        ),
        magic=magic,
        symbol="XAUUSD.f",
        now_utc=now + timedelta(minutes=1),
    )
    decision = guard.evaluate_trade(
        intent=prior_intent,
        symbol_info=_make_symbol_info(),
        snapshot=snapshot,
    )

    assert snapshot.history_synced is False
    assert snapshot.note is not None and "999" in snapshot.note
    assert store.get_history_watermark_msc(account_key, magic) == previous_watermark
    assert decision.allowed is False
    assert "chưa đồng bộ" in decision.reason.lower()
    store.close()


@pytest.mark.parametrize("snapshot_symbol", ["XAUUSD.f", None])
def test_partial_history_missing_persisted_position_blocks_and_preserves_watermark(
    tmp_path,
    snapshot_symbol: Optional[str],
):
    store = RiskPersistence(tmp_path / "risk.sqlite3")
    account_key = "demo:123"
    magic = 12345
    now = datetime(2026, 12, 17, 4, tzinfo=timezone.utc)
    store.sync_equity(account_key, magic, 1000.0, 0.0, now)
    persisted_close = ClosedPositionSummary(
        position_id=99,
        symbol="XAUUSD.f",
        magic=magic,
        net_pnl=-1.0,
        close_time_msc=_to_msc(datetime(2026, 12, 17, 3, tzinfo=timezone.utc)),
    )
    store.sync_closed_positions(account_key, magic, [persisted_close], now)
    previous_watermark = store.get_history_watermark_msc(account_key, magic)
    guard = RiskGuard(
        config=make_test_risk_config(block_when_history_unsynced=False),
        persistence=store,
        account_key=account_key,
        magic=magic,
    )

    snapshot = guard.build_snapshot(
        connector=FakeMT5ConnectorWithMargin(
            closed_positions=[
                ClosedPositionSummary(
                    position_id=1,
                    symbol="XAUUSD.f",
                    magic=magic,
                    net_pnl=-0.5,
                    close_time_msc=_to_msc(
                        datetime(2026, 12, 17, 1, tzinfo=timezone.utc)
                    ),
                )
            ]
        ),
        magic=magic,
        symbol=snapshot_symbol,
        now_utc=now + timedelta(minutes=1),
    )
    decision = guard.evaluate_trade(
        intent=TradeIntent(
            symbol="XAUUSD.f",
            side=OrderSide.BUY,
            entry_price=100.0,
            stop_loss=99.0,
        ),
        symbol_info=_make_symbol_info(),
        snapshot=snapshot,
    )

    assert snapshot.history_synced is False
    assert snapshot.note is not None and "99" in snapshot.note
    assert store.get_history_watermark_msc(account_key, magic) == previous_watermark
    assert decision.allowed is False
    store.close()


class FakeMT5ConnectorWithMargin(MT5Connector):
    def __init__(
        self,
        *,
        balance: float = 1000.0,
        equity: float = 1000.0,
        free_margin: float = 1000.0,
        open_positions: Optional[list[OpenPositionInfo]] = None,
        closed_positions: Optional[list[ClosedPositionSummary]] = None,
    ) -> None:
        self._balance = balance
        self._equity = equity
        self._free_margin = free_margin
        self._open_positions = list(open_positions or [])
        self._closed_positions = list(closed_positions or [])
        self._connected = True

    def get_account_metrics(self) -> tuple[float, float]:
        return self._balance, self._equity

    def get_free_margin(self) -> float:
        return self._free_margin

    def get_open_positions(
        self,
        symbol: Optional[str] = None,
        magic: Optional[int] = None,
    ) -> list[OpenPositionInfo]:
        items = self._open_positions
        if symbol is not None:
            items = [p for p in items if p.symbol == symbol]
        if magic is not None:
            items = [p for p in items if p.magic == magic]
        return list(items)

    def get_closed_positions_by_magic(
        self,
        magic: int,
        from_utc: datetime,
        to_utc: Optional[datetime] = None,
        symbol: Optional[str] = None,
    ) -> list[ClosedPositionSummary]:
        items = [p for p in self._closed_positions if p.magic == magic]
        if symbol is not None:
            items = [p for p in items if p.symbol == symbol]
        return list(items)


def test_guard_uses_injected_simulation_clock_for_snapshot_time():
    now = datetime(2026, 12, 17, 5, tzinfo=timezone.utc)
    clock = SimulationClock(now)
    guard = RiskGuard(config=make_test_risk_config(), clock=clock)

    snapshot = guard.build_snapshot(
        connector=FakeMT5ConnectorWithMargin(),
        magic=12345,
        symbol="XAUUSD.f",
    )

    assert snapshot.evaluated_at_utc == now
    assert snapshot.day_start_utc == datetime(2026, 12, 17, tzinfo=timezone.utc)


def _make_symbol_info(
    *,
    symbol: str = "XAUUSD.f",
    spread_points: int = 20,
    tick_value: float = 0.01,
) -> SymbolInfo:
    return SymbolInfo(
        symbol=symbol,
        digits=2,
        point=0.01,
        tick_size=0.01,
        tick_value=tick_value,
        volume_min=0.01,
        volume_max=10.0,
        volume_step=0.01,
        spread_points=spread_points,
        bid=3679.80,
        ask=3680.00,
    )


def test_guard_blocks_when_projected_open_risk_exceeds_max_total_open_risk_pct():
    now = datetime(2026, 12, 17, 4, 0, 0, tzinfo=timezone.utc)
    # Equity = 1000.0; lệnh mới risk 1.0% = $10; lệnh đang mở risk $35 (3.5%)
    # Tổng dự kiến = $45 (4.5%) > max_total_open_risk_pct (4.0%)
    guard = RiskGuard(
        make_test_risk_config(
            risk_per_trade_pct=1.0,
            max_open_positions=5,
            max_positions_per_symbol=5,
            max_total_open_risk_pct=4.0,
        )
    )

    xau_spec = _make_symbol_info(
        symbol="XAUUSD.f",
        tick_value=0.1,
    )
    eur_spec = _make_symbol_info(symbol="EURUSD.f")

    # Vị thế EURUSD đang mở: BUY 0.07 lot, entry 1.0800, sl 1.0750 -> khoảng cách 0.0050
    # Với tick_size=0.01, tick_value=0.01 (theo test helper): ticks = 0.5 -> 0.5 * 0.01 * 0.07 = 0.00035
    # Dùng XAUUSD đang mở: BUY 1.75 lot, entry 3680.00, sl 3678.00 -> ticks = 200 -> 200 * 0.01 * 1.75 = $35.0
    connector = FakeMT5ConnectorWithMargin(
        balance=1000.0,
        equity=1000.0,
        free_margin=950.0,
        open_positions=[
            OpenPositionInfo(
                ticket=1,
                position_id=1,
                symbol="XAUUSD.f",
                side=OrderSide.BUY,
                volume=1.75,
                price_open=3680.00,
                sl=3678.00,
                tp=3686.00,
                magic=12345,
                comment="",
            )
        ],
    )

    snap = guard.build_snapshot(
        connector=connector,
        magic=12345,
        symbol="EURUSD.f",
        now_utc=now,
        symbol_info_resolver=lambda sym: xau_spec if sym == "XAUUSD.f" else eur_spec,
    )
    assert snap.open_risk_amount == pytest.approx(35.0)
    assert snap.open_risk_pct == pytest.approx(3.5)

    intent_new = TradeIntent(
        symbol="EURUSD.f",
        side=OrderSide.BUY,
        entry_price=3680.00,
        stop_loss=3678.00,
        take_profit=3684.00,
        strategy_name="smc_test",
    )
    decision = guard.evaluate_trade(
        intent=intent_new,
        symbol_info=eur_spec,
        snapshot=snap,
    )

    assert decision.allowed is False
    assert decision.lot == 0.0
    assert "tổng rủi ro mở" in decision.reason


def test_guard_blocks_new_trade_when_existing_position_risk_cannot_be_quantified():
    now = datetime(2026, 12, 17, 4, 0, 0, tzinfo=timezone.utc)
    guard = RiskGuard(
        make_test_risk_config(
            max_open_positions=5,
            max_positions_per_symbol=5,
            max_total_open_risk_pct=100.0,
        )
    )
    spec = _make_symbol_info(symbol="XAUUSD.f")
    connector = FakeMT5ConnectorWithMargin(
        open_positions=[
            OpenPositionInfo(
                ticket=1,
                position_id=1,
                symbol="XAUUSD.f",
                side=OrderSide.BUY,
                volume=0.1,
                price_open=3680.0,
                sl=0.0,
                tp=3684.0,
                magic=12345,
                comment="manual without stop loss",
            )
        ]
    )

    snapshot = guard.build_snapshot(
        connector=connector,
        magic=12345,
        symbol="XAUUSD.f",
        now_utc=now,
        symbol_info_resolver=lambda symbol: spec if symbol == "XAUUSD.f" else None,
    )
    decision = guard.evaluate_trade(
        intent=TradeIntent(
            symbol="XAUUSD.f",
            side=OrderSide.BUY,
            entry_price=3680.0,
            stop_loss=3678.0,
        ),
        symbol_info=spec,
        snapshot=snapshot,
    )

    assert snapshot.open_risk_amount == 0.0
    assert snapshot.unquantified_open_risk_count == 1
    assert decision.allowed is False
    assert "không thể định lượng rủi ro" in decision.reason.lower()


def test_guard_blocks_when_required_margin_exceeds_usable_free_margin():
    now = datetime(2026, 12, 17, 4, 0, 0, tzinfo=timezone.utc)
    # Equity = 1000.0, risk_per_trade_pct = 2.0% ($20), SL distance = 2.00 ($2/lot) -> lot = 10.0
    # Broker margin calculator returns $120 per lot -> required_margin = $1200.
    # free_margin = 1000.0, buffer = 20% -> usable_free_margin = 800.0 (< 1200.0)
    guard = RiskGuard(
        make_test_risk_config(
            risk_per_trade_pct=2.0,
            max_total_open_risk_pct=10.0,
            min_free_margin_buffer_pct=20.0,
        ),
        margin_calculator=lambda _intent, lot: 120.0 * lot,
    )
    spec = _make_symbol_info(symbol="XAUUSD.f")
    connector = FakeMT5ConnectorWithMargin(
        balance=1000.0,
        equity=1000.0,
        free_margin=1000.0,
        open_positions=[],
    )

    snap = guard.build_snapshot(connector=connector, magic=12345, symbol="XAUUSD.f", now_utc=now)
    intent = TradeIntent(
        symbol="XAUUSD.f",
        side=OrderSide.BUY,
        entry_price=3680.00,
        stop_loss=3678.00,
        take_profit=3684.00,
        strategy_name="smc_test",
    )
    decision = guard.evaluate_trade(
        intent=intent,
        symbol_info=spec,
        snapshot=snap,
    )

    assert decision.allowed is False
    assert decision.lot == 0.0
    assert "free margin" in decision.reason


@pytest.mark.parametrize(
    ("margin_calculator", "expected_reason"),
    [
        (None, "Chưa cấu hình bộ tính margin"),
        (lambda _intent, _lot: 0.0, "Broker không trả về margin"),
    ],
)
def test_guard_blocks_when_required_margin_cannot_be_verified(
    margin_calculator,
    expected_reason: str,
):
    now = datetime(2026, 12, 17, 4, 0, tzinfo=timezone.utc)
    guard = RiskGuard(
        make_test_risk_config(max_total_open_risk_pct=100.0),
        margin_calculator=margin_calculator,
    )
    connector = FakeMT5ConnectorWithMargin()
    snapshot = guard.build_snapshot(
        connector=connector,
        magic=12345,
        symbol="XAUUSD.f",
        now_utc=now,
    )
    intent = TradeIntent(
        symbol="XAUUSD.f",
        side=OrderSide.BUY,
        entry_price=3680.00,
        stop_loss=3678.00,
        take_profit=3684.00,
        strategy_name="missing_margin_test",
    )

    decision = guard.evaluate_trade(
        intent,
        _make_symbol_info(symbol="XAUUSD.f"),
        snapshot,
    )

    assert decision.allowed is False
    assert expected_reason in decision.reason


def test_guard_blocks_when_consecutive_loss_limit_is_reached():
    now = datetime(2026, 12, 17, 4, 0, 0, tzinfo=timezone.utc)
    closed_positions = [
        ClosedPositionSummary(
            position_id=1,
            symbol="XAUUSD.f",
            magic=12345,
            net_pnl=5.0,
            close_time_msc=_to_msc(datetime(2026, 12, 17, 1, 0, tzinfo=timezone.utc)),
        ),
        ClosedPositionSummary(
            position_id=2,
            symbol="XAUUSD.f",
            magic=12345,
            net_pnl=-2.0,
            close_time_msc=_to_msc(datetime(2026, 12, 17, 2, 0, tzinfo=timezone.utc)),
        ),
        ClosedPositionSummary(
            position_id=3,
            symbol="XAUUSD.f",
            magic=12345,
            net_pnl=-3.0,
            close_time_msc=_to_msc(datetime(2026, 12, 17, 3, 0, tzinfo=timezone.utc)),
        ),
    ]
    guard = RiskGuard(
        make_test_risk_config(
            max_consecutive_losses=2,
            max_daily_loss_pct=10.0,
            max_total_open_risk_pct=10.0,
        )
    )
    connector = FakeMT5ConnectorWithMargin(closed_positions=closed_positions)
    spec = SymbolInfo(
        symbol="XAUUSD.f",
        digits=2,
        point=0.01,
        tick_size=0.01,
        tick_value=0.01,
        volume_min=0.01,
        volume_max=10.0,
        volume_step=0.01,
        spread_points=20,
        bid=3679.80,
        ask=3680.00,
    )

    snapshot = guard.build_snapshot(
        connector=connector,
        magic=12345,
        symbol="XAUUSD.f",
        now_utc=now,
    )
    intent = TradeIntent(
        symbol="XAUUSD.f",
        side=OrderSide.BUY,
        entry_price=3680.00,
        stop_loss=3678.00,
        take_profit=3684.00,
        strategy_name="smc_test",
    )

    decision = guard.evaluate_trade(intent=intent, symbol_info=spec, snapshot=snapshot)

    assert snapshot.consecutive_losses == 2
    assert decision.allowed is False
    assert decision.lot == 0.0
    assert "chuỗi thua liên tiếp (2/2)" in decision.reason


def test_guard_resets_consecutive_loss_count_after_non_loss():
    now = datetime(2026, 12, 17, 4, 0, 0, tzinfo=timezone.utc)
    closed_positions = [
        ClosedPositionSummary(
            position_id=1,
            symbol="XAUUSD.f",
            magic=12345,
            net_pnl=-2.0,
            close_time_msc=_to_msc(datetime(2026, 12, 17, 1, 0, tzinfo=timezone.utc)),
        ),
        ClosedPositionSummary(
            position_id=2,
            symbol="XAUUSD.f",
            magic=12345,
            net_pnl=0.0,
            close_time_msc=_to_msc(datetime(2026, 12, 17, 2, 0, tzinfo=timezone.utc)),
        ),
        ClosedPositionSummary(
            position_id=3,
            symbol="XAUUSD.f",
            magic=12345,
            net_pnl=-3.0,
            close_time_msc=_to_msc(datetime(2026, 12, 17, 3, 0, tzinfo=timezone.utc)),
        ),
    ]
    guard = RiskGuard(make_test_risk_config(max_consecutive_losses=2))
    connector = FakeMT5ConnectorWithMargin(closed_positions=closed_positions)

    snapshot = guard.build_snapshot(
        connector=connector,
        magic=12345,
        symbol="XAUUSD.f",
        now_utc=now,
    )

    assert snapshot.consecutive_losses == 1


def test_guard_uses_millisecond_close_time_for_daily_realized_pnl():
    now = datetime(2026, 12, 17, 4, 0, 0, tzinfo=timezone.utc)
    closed_position = ClosedPositionSummary(
        position_id=1,
        symbol="XAUUSD.f",
        magic=12345,
        net_pnl=-12.5,
        close_time_msc=_to_msc(datetime(2026, 12, 17, 3, 0, tzinfo=timezone.utc)),
    )
    guard = RiskGuard(make_test_risk_config())
    connector = FakeMT5ConnectorWithMargin(closed_positions=[closed_position])

    snapshot = guard.build_snapshot(
        connector=connector,
        magic=12345,
        symbol="XAUUSD.f",
        now_utc=now,
    )

    assert snapshot.realized_pnl == pytest.approx(-12.5)


@pytest.mark.parametrize(
    ("include_unrealized", "expected_allowed"),
    [(False, True), (True, False)],
)
def test_guard_respects_include_unrealized_daily_loss_setting(
    include_unrealized: bool,
    expected_allowed: bool,
):
    now = datetime(2026, 12, 17, 4, 0, tzinfo=timezone.utc)
    guard = RiskGuard(
        make_test_risk_config(
            risk_per_trade_pct=0.1,
            max_daily_loss_pct=2.0,
            max_total_open_risk_pct=100.0,
            min_free_margin_buffer_pct=0.0,
            include_unrealized_in_daily_loss=include_unrealized,
        ),
        margin_calculator=lambda _intent, _lot: 1.0,
    )
    snapshot = AccountRiskSnapshot(
        evaluated_at_utc=now,
        day_start_utc=datetime(2026, 12, 17, tzinfo=timezone.utc),
        balance=1000.0,
        equity=975.0,
        free_margin=10_000.0,
        open_positions_count=0,
        symbol_open_positions_count=0,
        open_risk_amount=0.0,
        open_risk_pct=0.0,
        realized_pnl=0.0,
        unrealized_pnl=-25.0,
        day_start_equity=1000.0,
    )
    intent = TradeIntent(
        symbol="XAUUSD.f",
        side=OrderSide.BUY,
        entry_price=3680.00,
        stop_loss=3678.00,
        take_profit=3684.00,
        strategy_name="unrealized_daily_loss_test",
    )
    spec = _make_symbol_info(symbol="XAUUSD.f")

    decision = guard.evaluate_trade(intent, spec, snapshot)

    assert decision.allowed is expected_allowed
    if include_unrealized:
        assert "lỗ ngày" in decision.reason
        assert "(-25.00 <= -20.00)" in decision.reason


@pytest.mark.parametrize(
    ("balance", "equity"),
    [(500.0, 400.0), (0.0, 500.0)],
)
def test_guard_uses_balance_or_equity_as_no_persistence_daily_capital(
    balance: float,
    equity: float,
):
    now = datetime(2026, 12, 17, 4, 0, tzinfo=timezone.utc)
    guard = RiskGuard(
        make_test_risk_config(max_daily_loss_pct=2.0, max_total_open_risk_pct=100.0)
    )
    snapshot = guard.build_snapshot(
        connector=FakeMT5ConnectorWithMargin(
            balance=balance,
            equity=equity,
            free_margin=equity,
        ),
        magic=12345,
        symbol="XAUUSD.f",
        now_utc=now,
    )
    expected_day_start_equity = balance if balance > 0 else equity
    assert snapshot.day_start_equity == pytest.approx(expected_day_start_equity)
    snapshot = replace(snapshot, day_start_equity=0.0, realized_pnl=-11.0)
    intent = TradeIntent(
        symbol="XAUUSD.f",
        side=OrderSide.BUY,
        entry_price=3680.00,
        stop_loss=3678.00,
        take_profit=3684.00,
        strategy_name="daily_loss_fallback_test",
    )
    spec = _make_symbol_info(symbol="XAUUSD.f")

    decision = guard.evaluate_trade(intent, spec, snapshot)

    assert decision.allowed is False
    assert "lỗ ngày" in decision.reason
    assert (
        f"(-11.00 <= -{expected_day_start_equity * 0.02:.2f})"
        in decision.reason
    )


def test_guard_uses_persisted_day_start_equity_after_restart(tmp_path):
    now = datetime(2026, 12, 17, 4, 0, tzinfo=timezone.utc)
    database_path = tmp_path / "risk.sqlite3"
    initial_store = RiskPersistence(database_path)
    initial_store.sync_equity("demo:123", 12345, 1000.0, 0.0, now)
    initial_store.close()

    store = RiskPersistence(database_path)
    guard = RiskGuard(
        make_test_risk_config(
            max_daily_loss_pct=2.0,
            max_total_open_risk_pct=100.0,
            min_free_margin_buffer_pct=0.0,
        ),
        persistence=store,
        account_key="demo:123",
        magic=12345,
        margin_calculator=lambda _intent, _lot: 1.0,
    )
    closed_position = ClosedPositionSummary(
        position_id=1,
        symbol="XAUUSD.f",
        magic=12345,
        net_pnl=-18.0,
        close_time_msc=_to_msc(datetime(2026, 12, 17, 3, 0, tzinfo=timezone.utc)),
    )
    snapshot = guard.build_snapshot(
        connector=FakeMT5ConnectorWithMargin(
            balance=800.0,
            equity=800.0,
            free_margin=800.0,
            closed_positions=[closed_position],
        ),
        magic=12345,
        symbol="XAUUSD.f",
        now_utc=now,
    )
    intent = TradeIntent(
        symbol="XAUUSD.f",
        side=OrderSide.BUY,
        entry_price=3680.00,
        stop_loss=3678.00,
        take_profit=3684.00,
        strategy_name="daily_loss_restart_test",
    )
    spec = _make_symbol_info(symbol="XAUUSD.f")

    decision_within_start_equity_limit = guard.evaluate_trade(intent, spec, snapshot)
    decision_at_start_equity_limit = guard.evaluate_trade(
        intent,
        spec,
        replace(snapshot, realized_pnl=-20.0),
    )
    store.close()

    assert snapshot.balance == pytest.approx(800.0)
    assert snapshot.equity == pytest.approx(800.0)
    assert snapshot.day_start_equity == pytest.approx(1000.0)
    assert decision_within_start_equity_limit.allowed is True
    assert decision_at_start_equity_limit.allowed is False
    assert "lỗ ngày" in decision_at_start_equity_limit.reason


def test_guard_resets_persisted_day_start_equity_on_new_utc_date(tmp_path):
    database_path = tmp_path / "risk.sqlite3"
    previous_day = datetime(2026, 12, 17, 23, 59, tzinfo=timezone.utc)
    initial_store = RiskPersistence(database_path)
    initial_store.sync_equity("demo:123", 12345, 1000.0, 0.0, previous_day)
    initial_store.close()

    store = RiskPersistence(database_path)
    guard = RiskGuard(
        make_test_risk_config(),
        persistence=store,
        account_key="demo:123",
        magic=12345,
    )
    snapshot = guard.build_snapshot(
        connector=FakeMT5ConnectorWithMargin(
            balance=900.0,
            equity=900.0,
            free_margin=900.0,
        ),
        magic=12345,
        symbol="XAUUSD.f",
        now_utc=datetime(2026, 12, 18, 0, 1, tzinfo=timezone.utc),
    )
    store.close()

    assert snapshot.day_start_equity == pytest.approx(900.0)
    assert snapshot.peak_equity == pytest.approx(1000.0)


def test_guard_blocks_buy_with_stop_loss_above_entry():
    now = datetime(2026, 12, 17, 4, 0, tzinfo=timezone.utc)
    guard = RiskGuard(make_test_risk_config())
    connector = FakeMT5ConnectorWithMargin()
    spec = _make_symbol_info(symbol="XAUUSD.f")
    snapshot = guard.build_snapshot(
        connector=connector,
        magic=12345,
        symbol="XAUUSD.f",
        now_utc=now,
    )
    intent = TradeIntent(
        symbol="XAUUSD.f",
        side=OrderSide.BUY,
        entry_price=3680.00,
        stop_loss=3681.00,
        take_profit=3684.00,
        strategy_name="invalid_sl_test",
    )

    decision = guard.evaluate_trade(intent=intent, symbol_info=spec, snapshot=snapshot)

    assert decision.allowed is False
    assert decision.lot == 0.0
    assert "Stop loss không hợp lệ" in decision.reason


def test_guard_restores_loss_streak_after_restart(tmp_path):
    now = datetime(2026, 12, 17, 4, 0, tzinfo=timezone.utc)
    closed_positions = [
        ClosedPositionSummary(
            position_id=1,
            symbol="XAUUSD.f",
            magic=12345,
            net_pnl=-2.0,
            close_time_msc=_to_msc(datetime(2026, 12, 17, 2, 0, tzinfo=timezone.utc)),
        ),
        ClosedPositionSummary(
            position_id=2,
            symbol="XAUUSD.f",
            magic=12345,
            net_pnl=-3.0,
            close_time_msc=_to_msc(datetime(2026, 12, 17, 3, 0, tzinfo=timezone.utc)),
        ),
    ]
    database_path = tmp_path / "risk.sqlite3"
    first_store = RiskPersistence(database_path)
    first_guard = RiskGuard(
        make_test_risk_config(max_consecutive_losses=2),
        persistence=first_store,
        account_key="demo:123",
        magic=12345,
    )
    first_snapshot = first_guard.build_snapshot(
        connector=FakeMT5ConnectorWithMargin(closed_positions=closed_positions),
        magic=12345,
        symbol="XAUUSD.f",
        now_utc=now,
    )
    assert first_snapshot.consecutive_losses == 2
    first_store.close()

    restarted_store = RiskPersistence(database_path)
    restarted_guard = RiskGuard(
        make_test_risk_config(max_consecutive_losses=2),
        persistence=restarted_store,
        account_key="demo:123",
        magic=12345,
    )
    restarted_snapshot = restarted_guard.build_snapshot(
        connector=FakeMT5ConnectorWithMargin(closed_positions=[]),
        magic=12345,
        symbol="XAUUSD.f",
        now_utc=now,
    )
    restarted_store.close()

    assert restarted_snapshot.consecutive_losses == 2


def test_guard_blocks_drawdown_from_persisted_equity_peak(tmp_path):
    now = datetime(2026, 12, 17, 4, 0, tzinfo=timezone.utc)
    database_path = tmp_path / "risk.sqlite3"
    initial_store = RiskPersistence(database_path)
    initial_store.sync_equity("demo:123", 12345, 1200.0, 0.0, now)
    initial_store.close()

    store = RiskPersistence(database_path)
    guard = RiskGuard(
        make_test_risk_config(
            max_daily_loss_pct=100.0,
            max_drawdown_pct=10.0,
            max_total_open_risk_pct=100.0,
        ),
        persistence=store,
        account_key="demo:123",
        magic=12345,
    )
    connector = FakeMT5ConnectorWithMargin(balance=1080.0, equity=1080.0)
    snapshot = guard.build_snapshot(
        connector=connector,
        magic=12345,
        symbol="XAUUSD.f",
        now_utc=now,
    )
    intent = TradeIntent(
        symbol="XAUUSD.f",
        side=OrderSide.BUY,
        entry_price=3680.00,
        stop_loss=3678.00,
        take_profit=3684.00,
        strategy_name="smc_test",
    )

    decision = guard.evaluate_trade(
        intent=intent,
        symbol_info=_make_symbol_info(symbol="XAUUSD.f"),
        snapshot=snapshot,
    )
    store.close()

    assert snapshot.peak_equity == pytest.approx(1200.0)
    assert decision.allowed is False
    assert "drawdown từ equity đỉnh" in decision.reason
    assert "10.00% >= 10.00%" in decision.reason