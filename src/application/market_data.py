from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from src.core.time import Clock, SystemClock, ensure_utc
from src.market_data import Candle, CandleRepository, MarketDataProvider, Timeframe


DEFAULT_SYNC_CHUNK_BARS = 3000
DEFAULT_INCREMENTAL_LOOKBACK = timedelta(days=1)


@dataclass(frozen=True)
class MarketDataSyncResult:
    symbol: str
    timeframe: Timeframe
    from_utc: datetime
    to_utc: datetime
    chunks_completed: int
    bars_received: int
    bars_in_store: int


class HistoricalMarketDataService:
    """Fetch native MT5 candles in bounded ranges and load them for offline use."""

    def __init__(
        self,
        provider: MarketDataProvider,
        repository: CandleRepository,
        clock: Optional[Clock] = None,
    ) -> None:
        self.provider = provider
        self.repository = repository
        self.clock = clock if clock is not None else SystemClock()

    def sync(
        self,
        symbol: str,
        timeframe: Timeframe,
        initial_from_utc: datetime | None = None,
        to_utc: datetime | None = None,
        lookback: timedelta = DEFAULT_INCREMENTAL_LOOKBACK,
        chunk_duration: timedelta | None = None,
    ) -> MarketDataSyncResult:
        progress = self.repository.get_backfill_progress(symbol, timeframe)
        if progress is not None:
            if initial_from_utc is not None and _normalize_utc(
                initial_from_utc,
                "initial_from_utc",
            ) != progress[0]:
                raise ValueError(
                    "initial_from_utc differs from the interrupted backfill."
                )
            return self._resume_backfill(
                symbol,
                timeframe,
                progress,
                chunk_duration,
            )

        latest_open_time = self.repository.get_latest_open_time(symbol, timeframe)
        if latest_open_time is None:
            if initial_from_utc is None:
                oldest_open_time = self.provider.get_oldest_candle_time(
                    symbol,
                    timeframe,
                )
                if oldest_open_time is None:
                    raise ValueError(
                        f"MT5 has no available {timeframe.value} candles for '{symbol}'."
                    )
                start = _normalize_utc(oldest_open_time, "oldest candle time")
            else:
                start = _normalize_utc(initial_from_utc, "initial_from_utc")
            end = self._resolve_end(to_utc)
            resolved_chunk = _resolve_chunk_duration(timeframe, chunk_duration)
            progress = self.repository.begin_backfill(
                symbol,
                timeframe,
                start,
                end,
            )
            if progress[0] != start or progress[1] != end:
                raise ValueError("An interrupted backfill exists with different bounds.")
            return self._resume_backfill(symbol, timeframe, progress, resolved_chunk)
        return self.sync_incremental(
            symbol,
            timeframe,
            to_utc,
            lookback,
            chunk_duration,
        )

    def fetch_and_store(
        self,
        symbol: str,
        timeframe: Timeframe,
        from_utc: datetime,
        to_utc: datetime,
    ) -> list[Candle]:
        candles = self.provider.get_candles(
            symbol,
            timeframe,
            from_utc,
            to_utc,
        )
        self.repository.upsert_candles(candles)
        return candles

    def backfill(
        self,
        symbol: str,
        timeframe: Timeframe,
        from_utc: datetime,
        to_utc: datetime | None = None,
        chunk_duration: timedelta | None = None,
    ) -> MarketDataSyncResult:
        start = _normalize_utc(from_utc, "from_utc")
        end = self._resolve_end(to_utc)
        resolved_chunk = _resolve_chunk_duration(timeframe, chunk_duration)
        return self._sync_range(symbol, timeframe, start, end, resolved_chunk)

    def sync_incremental(
        self,
        symbol: str,
        timeframe: Timeframe,
        to_utc: datetime | None = None,
        lookback: timedelta = DEFAULT_INCREMENTAL_LOOKBACK,
        chunk_duration: timedelta | None = None,
    ) -> MarketDataSyncResult:
        if lookback <= timedelta(0):
            raise ValueError("lookback must be greater than zero.")
        latest_open_time = self.repository.get_latest_open_time(symbol, timeframe)
        if latest_open_time is None:
            raise ValueError(
                "No stored candles exist for this series; run backfill first."
            )
        return self.backfill(
            symbol,
            timeframe,
            latest_open_time - lookback,
            to_utc,
            chunk_duration,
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

    def _sync_range(
        self,
        symbol: str,
        timeframe: Timeframe,
        from_utc: datetime,
        to_utc: datetime,
        chunk_duration: timedelta,
    ) -> MarketDataSyncResult:
        if not symbol.strip():
            raise ValueError("Symbol must not be empty.")
        if not isinstance(timeframe, Timeframe):
            raise ValueError("Timeframe must be a Timeframe.")
        if from_utc > to_utc:
            raise ValueError("from_utc must be earlier than or equal to to_utc.")
        if chunk_duration <= timedelta(0):
            raise ValueError("chunk_duration must be greater than zero.")

        chunks_completed = 0
        bars_received = 0
        chunk_start = from_utc
        while True:
            chunk_end = min(chunk_start + chunk_duration, to_utc)
            candles = self.fetch_and_store(
                symbol,
                timeframe,
                chunk_start,
                chunk_end,
            )
            chunks_completed += 1
            bars_received += len(candles)
            if chunk_end == to_utc:
                break
            chunk_start = chunk_end - timeframe.duration

        stored_bars = self.repository.count_candles(
            symbol,
            timeframe,
            from_utc,
            to_utc,
        )
        return MarketDataSyncResult(
            symbol=symbol,
            timeframe=timeframe,
            from_utc=from_utc,
            to_utc=to_utc,
            chunks_completed=chunks_completed,
            bars_received=bars_received,
            bars_in_store=stored_bars,
        )

    def _resume_backfill(
        self,
        symbol: str,
        timeframe: Timeframe,
        progress: tuple[datetime, datetime, datetime],
        chunk_duration: timedelta | None = None,
    ) -> MarketDataSyncResult:
        start, end, chunk_start = progress
        duration = _resolve_chunk_duration(timeframe, chunk_duration)
        chunks_completed = 0
        bars_received = 0
        while chunk_start <= end:
            current_chunk_start = chunk_start
            chunk_end = min(current_chunk_start + duration, end)
            candles = self.fetch_and_store(
                symbol,
                timeframe,
                current_chunk_start,
                chunk_end,
            )
            chunks_completed += 1
            bars_received += len(candles)
            if chunk_end == end:
                self.repository.finish_backfill(symbol, timeframe)
                break
            chunk_start = chunk_end - timeframe.duration
            self.repository.advance_backfill(
                symbol,
                timeframe,
                current_chunk_start,
                chunk_start,
            )
        else:
            self.repository.finish_backfill(symbol, timeframe)

        return MarketDataSyncResult(
            symbol=symbol,
            timeframe=timeframe,
            from_utc=start,
            to_utc=end,
            chunks_completed=chunks_completed,
            bars_received=bars_received,
            bars_in_store=self.repository.count_candles(
                symbol,
                timeframe,
                start,
                end,
            ),
        )

    def _resolve_end(self, to_utc: datetime | None) -> datetime:
        if to_utc is not None:
            return _normalize_utc(to_utc, "to_utc")
        return _normalize_utc(self.clock.now_utc(), "clock.now_utc()")


def _normalize_utc(value: datetime, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware.")
    return ensure_utc(value)


def _resolve_chunk_duration(
    timeframe: Timeframe,
    chunk_duration: timedelta | None,
) -> timedelta:
    if not isinstance(timeframe, Timeframe):
        raise ValueError("Timeframe must be a Timeframe.")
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
