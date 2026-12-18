from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum

from src.market_data import Candle, Timeframe


class SignalDirection(str, Enum):
    LONG = "long"
    SHORT = "short"


@dataclass(frozen=True)
class StrategyContext:
    symbol: str
    timeframe: Timeframe
    candles: Sequence[Candle]
    as_of_utc: datetime

    def __post_init__(self) -> None:
        if not self.symbol.strip():
            raise ValueError("Strategy context symbol must not be empty.")
        if not isinstance(self.timeframe, Timeframe):
            raise ValueError("Strategy context timeframe must be a Timeframe.")
        if self.as_of_utc.tzinfo is None or self.as_of_utc.utcoffset() is None:
            raise ValueError("Strategy context as_of_utc must be timezone-aware.")

        as_of_utc = self.as_of_utc.astimezone(timezone.utc)
        candles = tuple(self.candles)
        object.__setattr__(self, "as_of_utc", as_of_utc)
        object.__setattr__(self, "candles", candles)

        previous_open_time: datetime | None = None
        for candle in candles:
            if candle.symbol != self.symbol:
                raise ValueError("Strategy context candles must use its symbol.")
            if candle.timeframe != self.timeframe:
                raise ValueError("Strategy context candles must use its timeframe.")
            if (
                previous_open_time is not None
                and candle.open_time_utc <= previous_open_time
            ):
                raise ValueError(
                    "Strategy context candles must be strictly chronological."
                )
            if candle.close_time_utc > as_of_utc:
                raise ValueError(
                    "Strategy context cannot include an incomplete or future candle."
                )
            previous_open_time = candle.open_time_utc


@dataclass(frozen=True)
class StrategySignal:
    symbol: str
    direction: SignalDirection
    strategy_name: str
    generated_at_utc: datetime

    def __post_init__(self) -> None:
        if not self.symbol.strip():
            raise ValueError("Strategy signal symbol must not be empty.")
        if not isinstance(self.direction, SignalDirection):
            raise ValueError("Strategy signal direction must be a SignalDirection.")
        if not self.strategy_name.strip():
            raise ValueError("Strategy signal strategy_name must not be empty.")
        if (
            self.generated_at_utc.tzinfo is None
            or self.generated_at_utc.utcoffset() is None
        ):
            raise ValueError("Strategy signal timestamp must be timezone-aware.")
        object.__setattr__(
            self,
            "generated_at_utc",
            self.generated_at_utc.astimezone(timezone.utc),
        )
