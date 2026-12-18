from datetime import datetime, timezone

import pytest

from src.backtesting import BacktestConfig, BacktestEngine
from src.market_data import Candle, Timeframe
from src.strategy import (
    SignalDirection,
    Strategy,
    StrategyContext,
    StrategySignal,
)


def _candle(
    minute: int,
    open_price: float,
    close_price: float,
    *,
    spread_points: int = 2,
    second: int = 0,
) -> Candle:
    return Candle(
        symbol="XAUUSD.f",
        timeframe=Timeframe.M1,
        open_time_utc=datetime(
            2026,
            12,
            18,
            0,
            minute,
            second,
            tzinfo=timezone.utc,
        ),
        open=open_price,
        high=max(open_price, close_price) + 1,
        low=min(open_price, close_price) - 1,
        close=close_price,
        tick_volume=10,
        spread_points=spread_points,
        real_volume=0,
    )


class _ScheduledStrategy(Strategy):
    def __init__(self, signals: dict[int, SignalDirection]) -> None:
        self.signals = signals
        self.contexts: list[StrategyContext] = []

    @property
    def name(self) -> str:
        return "scheduled_test"

    def _evaluate(self, context: StrategyContext) -> StrategySignal | None:
        self.contexts.append(context)
        direction = self.signals.get(len(context.candles))
        if direction is None:
            return None
        return StrategySignal(
            symbol=context.symbol,
            direction=direction,
            strategy_name=self.name,
            generated_at_utc=context.as_of_utc,
        )


def _config(**overrides: float) -> BacktestConfig:
    values = {
        "initial_cash": 1000.0,
        "quantity": 2.0,
        "point_size": 0.1,
        "slippage_points": 1.0,
        "commission_per_unit": 0.25,
    }
    values.update(overrides)
    return BacktestConfig(**values)


def test_backtest_uses_only_closed_history_and_fills_next_bar_with_costs():
    candles = (
        _candle(0, 100.0, 101.0),
        _candle(1, 103.0, 104.0),
        _candle(2, 106.0, 108.0),
    )
    strategy = _ScheduledStrategy({1: SignalDirection.LONG})

    result = BacktestEngine(_config()).run(strategy, candles)

    assert [len(context.candles) for context in strategy.contexts] == [1, 2]
    assert [context.as_of_utc for context in strategy.contexts] == [
        datetime(2026, 12, 18, 0, 1, tzinfo=timezone.utc),
        datetime(2026, 12, 18, 0, 2, tzinfo=timezone.utc),
    ]
    assert strategy.contexts[0].candles == (candles[0],)
    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade.signal_time_utc == datetime(
        2026, 12, 18, 0, 1, tzinfo=timezone.utc
    )
    assert trade.entry_time_utc == candles[1].open_time_utc
    assert trade.entry_price == pytest.approx(103.3)
    assert trade.exit_time_utc == datetime(
        2026, 12, 18, 0, 3, tzinfo=timezone.utc
    )
    assert trade.exit_price == pytest.approx(107.9)
    assert trade.gross_pnl == pytest.approx(9.2)
    assert trade.commission == pytest.approx(1.0)
    assert trade.net_pnl == pytest.approx(8.2)
    assert result.final_cash == pytest.approx(1008.2)
    assert result.total_return_pct == pytest.approx(0.82)
    assert result.total_commission == pytest.approx(1.0)
    assert result.equity_curve[-1].equity == pytest.approx(result.final_cash)


def test_backtest_reverses_at_next_open_and_is_deterministic():
    candles = (
        _candle(0, 100.0, 101.0, spread_points=0),
        _candle(1, 103.0, 104.0, spread_points=0),
        _candle(2, 106.0, 108.0, spread_points=2),
    )
    config = _config(slippage_points=0.0, commission_per_unit=0.0)

    first = BacktestEngine(config).run(
        _ScheduledStrategy({1: SignalDirection.LONG, 2: SignalDirection.SHORT}),
        candles,
    )
    second = BacktestEngine(config).run(
        _ScheduledStrategy({1: SignalDirection.LONG, 2: SignalDirection.SHORT}),
        candles,
    )

    assert first == second
    assert len(first.trades) == 2
    assert first.trades[0].direction == SignalDirection.LONG
    assert first.trades[0].exit_time_utc == candles[2].open_time_utc
    assert first.trades[1].direction == SignalDirection.SHORT
    assert first.trades[1].entry_time_utc == candles[2].open_time_utc
    assert first.final_cash == pytest.approx(1001.6)


def test_backtest_rejects_empty_overlapping_and_mixed_candle_data():
    engine = BacktestEngine(_config())
    strategy = _ScheduledStrategy({})

    with pytest.raises(ValueError, match="at least one candle"):
        engine.run(strategy, ())

    overlapping = (
        _candle(0, 100.0, 101.0),
        _candle(0, 103.0, 104.0, second=30),
    )
    with pytest.raises(ValueError, match="non-overlapping"):
        engine.run(strategy, overlapping)

    mixed_symbol = (
        _candle(0, 100.0, 101.0),
        Candle(
            symbol="EURUSD",
            timeframe=Timeframe.M1,
            open_time_utc=datetime(2026, 12, 18, 0, 1, tzinfo=timezone.utc),
            open=1.0,
            high=1.2,
            low=0.9,
            close=1.1,
            tick_volume=10,
            spread_points=2,
            real_volume=0,
        ),
    )
    with pytest.raises(ValueError, match="one symbol"):
        engine.run(strategy, mixed_symbol)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("initial_cash", 0.0, "initial_cash"),
        ("quantity", -1.0, "quantity"),
        ("point_size", 0.0, "point_size"),
        ("slippage_points", -1.0, "slippage_points"),
        ("commission_per_unit", float("inf"), "finite"),
    ],
)
def test_backtest_config_rejects_invalid_values(field, value, message):
    with pytest.raises(ValueError, match=message):
        _config(**{field: value})

