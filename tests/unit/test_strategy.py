from datetime import datetime, timedelta, timezone

import pytest

from src.market_data import Candle, Timeframe
from src.strategy import (
    SignalDirection,
    Strategy,
    StrategyContext,
    StrategySignal,
)


def _candle(
    minute: int,
    *,
    symbol: str = "XAUUSD.f",
    timeframe: Timeframe = Timeframe.M1,
) -> Candle:
    return Candle(
        symbol=symbol,
        timeframe=timeframe,
        open_time_utc=datetime(2026, 12, 18, 0, minute, tzinfo=timezone.utc),
        open=100.0,
        high=102.0,
        low=99.0,
        close=101.0,
        tick_volume=10,
        spread_points=2,
        real_volume=0,
    )


class _BuyStrategy(Strategy):
    @property
    def name(self) -> str:
        return "test_buy"

    def _evaluate(self, context: StrategyContext) -> StrategySignal | None:
        if not context.candles:
            return None
        return StrategySignal(
            symbol=context.symbol,
            direction=SignalDirection.LONG,
            strategy_name=self.name,
            generated_at_utc=context.as_of_utc,
        )


def test_context_freezes_ordered_closed_candles_and_normalizes_as_of_to_utc():
    context = StrategyContext(
        symbol="XAUUSD.f",
        timeframe=Timeframe.M1,
        candles=[_candle(0), _candle(1)],
        as_of_utc=datetime(
            2026,
            12,
            18,
            2,
            2,
            tzinfo=timezone(timedelta(hours=2)),
        ),
    )

    assert isinstance(context.candles, tuple)
    assert context.as_of_utc == datetime(2026, 12, 18, 0, 2, tzinfo=timezone.utc)


def test_context_rejects_naive_evaluation_time():
    with pytest.raises(ValueError, match="timezone-aware"):
        StrategyContext(
            symbol="XAUUSD.f",
            timeframe=Timeframe.M1,
            candles=(),
            as_of_utc=datetime(2026, 12, 18),
        )


def test_context_rejects_incomplete_or_future_candles():
    with pytest.raises(ValueError, match="incomplete or future"):
        StrategyContext(
            symbol="XAUUSD.f",
            timeframe=Timeframe.M1,
            candles=(_candle(1),),
            as_of_utc=datetime(2026, 12, 18, 0, 1, 30, tzinfo=timezone.utc),
        )


@pytest.mark.parametrize(
    "candles",
    [
        (_candle(1), _candle(0)),
        (_candle(0), _candle(0)),
        (_candle(0), _candle(1, symbol="EURUSD")),
        (_candle(0), _candle(1, timeframe=Timeframe.M5)),
    ],
)
def test_context_rejects_non_chronological_or_mixed_candles(candles):
    with pytest.raises(ValueError):
        StrategyContext(
            symbol="XAUUSD.f",
            timeframe=Timeframe.M1,
            candles=candles,
            as_of_utc=datetime(2026, 12, 18, 0, 10, tzinfo=timezone.utc),
        )


def test_strategy_emits_signal_at_context_time_from_only_supplied_history():
    context = StrategyContext(
        symbol="XAUUSD.f",
        timeframe=Timeframe.M1,
        candles=(_candle(0), _candle(1)),
        as_of_utc=datetime(2026, 12, 18, 0, 2, tzinfo=timezone.utc),
    )

    signal = _BuyStrategy().evaluate(context)

    assert signal == StrategySignal(
        symbol="XAUUSD.f",
        direction=SignalDirection.LONG,
        strategy_name="test_buy",
        generated_at_utc=context.as_of_utc,
    )


def test_strategy_cannot_return_a_signal_for_a_future_time():
    class FutureSignalStrategy(_BuyStrategy):
        def _evaluate(self, context: StrategyContext) -> StrategySignal:
            return StrategySignal(
                symbol=context.symbol,
                direction=SignalDirection.LONG,
                strategy_name=self.name,
                generated_at_utc=context.as_of_utc + timedelta(minutes=1),
            )

    context = StrategyContext(
        symbol="XAUUSD.f",
        timeframe=Timeframe.M1,
        candles=(_candle(0),),
        as_of_utc=datetime(2026, 12, 18, 0, 1, tzinfo=timezone.utc),
    )

    with pytest.raises(ValueError, match="timestamp must match"):
        FutureSignalStrategy().evaluate(context)


def test_strategy_rejects_signal_with_wrong_symbol():
    class InvalidSignalStrategy(_BuyStrategy):
        @property
        def name(self) -> str:
            return "invalid_signal"

        def _evaluate(self, context: StrategyContext) -> StrategySignal:
            return StrategySignal(
                symbol="EURUSD",
                direction=SignalDirection.LONG,
                strategy_name="other_strategy",
                generated_at_utc=context.as_of_utc,
            )

    context = StrategyContext(
        symbol="XAUUSD.f",
        timeframe=Timeframe.M1,
        candles=(_candle(0),),
        as_of_utc=datetime(2026, 12, 18, 0, 1, tzinfo=timezone.utc),
    )

    with pytest.raises(ValueError, match="symbol must match"):
        InvalidSignalStrategy().evaluate(context)


def test_strategy_rejects_signal_with_wrong_strategy_name():
    class InvalidNameStrategy(_BuyStrategy):
        def _evaluate(self, context: StrategyContext) -> StrategySignal:
            return StrategySignal(
                symbol=context.symbol,
                direction=SignalDirection.LONG,
                strategy_name="other_strategy",
                generated_at_utc=context.as_of_utc,
            )

    context = StrategyContext(
        symbol="XAUUSD.f",
        timeframe=Timeframe.M1,
        candles=(_candle(0),),
        as_of_utc=datetime(2026, 12, 18, 0, 1, tzinfo=timezone.utc),
    )

    with pytest.raises(ValueError, match="name must match"):
        InvalidNameStrategy().evaluate(context)


def test_strategy_can_return_no_signal():
    context = StrategyContext(
        symbol="XAUUSD.f",
        timeframe=Timeframe.M1,
        candles=(),
        as_of_utc=datetime(2026, 12, 18, tzinfo=timezone.utc),
    )

    assert _BuyStrategy().evaluate(context) is None
