from datetime import datetime, timedelta, timezone

import pytest

from src.market_data import Candle, Timeframe


def _candle(
    *,
    open_time_utc: datetime | None = None,
    high: float = 102.0,
    low: float = 99.0,
    close: float = 101.0,
    tick_volume: int = 10,
) -> Candle:
    return Candle(
        symbol="XAUUSD.f",
        timeframe=Timeframe.M1,
        open_time_utc=(
            open_time_utc
            if open_time_utc is not None
            else datetime(2026, 12, 18, tzinfo=timezone.utc)
        ),
        open=100.0,
        high=high,
        low=low,
        close=close,
        tick_volume=tick_volume,
        spread_points=2,
        real_volume=0,
    )


def test_candle_normalizes_aware_open_time_to_utc():
    candle = _candle(
        open_time_utc=datetime(
            2026,
            12,
            18,
            2,
            tzinfo=timezone(timedelta(hours=2)),
        )
    )

    assert candle.open_time_utc == datetime(2026, 12, 18, tzinfo=timezone.utc)


def test_candle_rejects_naive_open_time():
    with pytest.raises(ValueError, match="timezone-aware"):
        _candle(open_time_utc=datetime(2026, 12, 18))


def test_candle_rejects_invalid_ohlc_and_volume():
    with pytest.raises(ValueError, match="Candle high"):
        _candle(high=98.0)
    with pytest.raises(ValueError, match="Candle low"):
        _candle(low=101.0)
    with pytest.raises(ValueError, match="finite"):
        _candle(close=float("nan"))
    with pytest.raises(ValueError, match="non-negative integers"):
        _candle(tick_volume=-1)


def test_timeframe_exposes_fixed_duration():
    assert Timeframe.H4.duration == timedelta(hours=4)
    candle = _candle()
    assert candle.close_time_utc == candle.open_time_utc + timedelta(minutes=1)
