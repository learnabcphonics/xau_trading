from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from src.core.time import Clock, SystemClock, ensure_utc
from src.market_data import (
    Candle,
    CandleRepository,
    MarketDataProvider,
    MarketDataQualityReport,
    TradingCalendarConfig,
    Timeframe,
    analyze_market_data_quality,
)


DEFAULT_SYNC_CHUNK_BARS = 3000


@dataclass(frozen=True)
class MarketDataSyncResult:
    symbol: str
    timeframe: Timeframe
    from_utc: datetime
    to_utc: datetime
    chunks_completed: int
    bars_received: int
    bars_in_store: int
    quality_report: MarketDataQualityReport
    first_candle_open_utc: datetime | None = None
    last_candle_open_utc: datetime | None = None


class HistoricalMarketDataService:
    """Fetch a bounded range of native candles and verify persisted results."""

    def __init__(
        self,
        provider: MarketDataProvider,
        repository: CandleRepository,
        clock: Optional[Clock] = None,
        calendar: TradingCalendarConfig | None = None,
    ) -> None:
        self.provider = provider
        self.repository = repository
        self.clock = clock if clock is not None else SystemClock()
        self.calendar = calendar

    def fetch_and_store(
        self,
        symbol: str,
        timeframe: Timeframe,
        from_utc: datetime,
        to_utc: datetime,
    ) -> list[Candle]:
        start = _normalize_utc(from_utc, "from_utc")
        end = _normalize_utc(to_utc, "to_utc")
        candles = self.provider.get_candles(symbol, timeframe, start, end)
        _validate_provider_candles(candles, symbol, timeframe, start, end)
        self.repository.upsert_candles(candles)
        return candles

    def sync_range(
        self,
        symbol: str,
        timeframe: Timeframe,
        from_utc: datetime,
        to_utc: datetime | None = None,
        chunk_duration: timedelta | None = None,
    ) -> MarketDataSyncResult:
        if not symbol.strip():
            raise ValueError("Symbol must not be empty.")
        if not isinstance(timeframe, Timeframe):
            raise ValueError("Timeframe must be a Timeframe.")
        start = _normalize_utc(from_utc, "from_utc")
        end = self._resolve_end(to_utc)
        if start > end:
            raise ValueError("from_utc must be earlier than or equal to to_utc.")
        duration = _resolve_chunk_duration(timeframe, chunk_duration)

        chunks_completed = 0
        bars_received = 0
        source_bars: dict[datetime, Candle] = {}
        chunk_start = start
        while chunk_start <= end:
            chunk_end = min(chunk_start + duration, end)
            candles = self.fetch_and_store(
                symbol,
                timeframe,
                chunk_start,
                chunk_end,
            )
            chunks_completed += 1
            bars_received += len(candles)
            source_bars.update(
                (candle.open_time_utc, candle)
                for candle in candles
            )
            if chunk_end == end:
                break
            chunk_start = chunk_end - timeframe.duration

        expected = sorted(
            source_bars.values(),
            key=lambda candle: candle.open_time_utc,
        )
        stored = self.repository.get_candles(
            symbol,
            timeframe,
            start,
            end,
        )
        if stored != expected:
            raise RuntimeError(
                "Market-data persistence verification failed: "
                f"expected {len(expected)} source candles, found {len(stored)} "
                "stored candles or values differed."
            )

        quality_report = analyze_market_data_quality(stored, self.calendar)
        return MarketDataSyncResult(
            symbol=symbol,
            timeframe=timeframe,
            from_utc=start,
            to_utc=end,
            chunks_completed=chunks_completed,
            bars_received=bars_received,
            bars_in_store=len(stored),
            first_candle_open_utc=(
                stored[0].open_time_utc if stored else None
            ),
            last_candle_open_utc=(
                stored[-1].open_time_utc if stored else None
            ),
            quality_report=quality_report,
        )

    def load_stored(
        self,
        symbol: str,
        timeframe: Timeframe,
        from_utc: datetime,
        to_utc: datetime,
    ) -> list[Candle]:
        return self.repository.get_candles(
            symbol,
            timeframe,
            from_utc,
            to_utc,
        )

    def _resolve_end(self, to_utc: datetime | None) -> datetime:
        if to_utc is not None:
            return _normalize_utc(to_utc, "to_utc")
        return _normalize_utc(self.clock.now_utc(), "clock.now_utc()")


def _validate_provider_candles(
    candles: list[Candle],
    symbol: str,
    timeframe: Timeframe,
    from_utc: datetime,
    to_utc: datetime,
) -> None:
    previous_open: datetime | None = None
    for candle in candles:
        if not isinstance(candle, Candle):
            raise ValueError("Market-data provider returned a non-Candle value.")
        if candle.symbol != symbol or candle.timeframe != timeframe:
            raise ValueError(
                "Market-data provider returned a candle for a different series."
            )
        if candle.open_time_utc < from_utc or candle.close_time_utc > to_utc:
            raise ValueError(
                "Market-data provider returned a candle outside the requested "
                "complete-bar range."
            )
        if previous_open is not None and candle.open_time_utc <= previous_open:
            raise ValueError(
                "Market-data provider candles must be strictly chronological "
                "and unique."
            )
        previous_open = candle.open_time_utc


def _normalize_utc(value: datetime, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware.")
    return ensure_utc(value)


def _resolve_chunk_duration(
    timeframe: Timeframe,
    chunk_duration: timedelta | None,
) -> timedelta:
    resolved = (
        timeframe.duration * DEFAULT_SYNC_CHUNK_BARS
        if chunk_duration is None
        else chunk_duration
    )
    if resolved <= timedelta(0):
        raise ValueError("chunk_duration must be greater than zero.")
    if resolved <= timeframe.duration:
        raise ValueError(
            "chunk_duration must be longer than one timeframe to allow safe overlap."
        )
    return resolved
