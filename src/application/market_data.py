from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from uuid import uuid4

from src.core.time import Clock, SystemClock, ensure_utc
from src.market_data import (
    Candle,
    CandleRepository,
    MarketDataProvider,
    MarketDataSyncManifest,
    MarketDataQualityReport,
    QualityStatus,
    TradingCalendarConfig,
    Timeframe,
    analyze_market_data_quality,
)


@dataclass(frozen=True)
class MarketDataSyncResult:
    run_id: str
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
        clock: Clock | None = None,
        calendar: TradingCalendarConfig | None = None,
        source_id: str = "MT5",
    ) -> None:
        self.provider = provider
        self.repository = repository
        self.clock = clock if clock is not None else SystemClock()
        self.calendar = calendar
        if not source_id.strip():
            raise ValueError("source_id must not be empty.")
        self.source_id = source_id

    def sync_range(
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
        start = _normalize_utc(from_utc, "from_utc")
        end = _normalize_utc(to_utc, "to_utc")
        if start > end:
            raise ValueError("from_utc must be earlier than or equal to to_utc.")
        duration = _resolve_chunk_duration(timeframe, chunk_duration)
        started_at = _normalize_utc(self.clock.now_utc(), "clock.now_utc()")
        run_id = uuid4().hex
        manifest = MarketDataSyncManifest(
            run_id=run_id,
            source_id=self.source_id,
            symbol=symbol,
            timeframe=timeframe,
            from_utc=start,
            to_utc=end,
            started_at_utc=started_at,
            completed_at_utc=started_at,
            bars_received=0,
            bars_stored=0,
            expected_candle_count=None,
            missing_candle_count=None,
            unexpected_candle_count=None,
            quality_status="RUNNING",
            calendar_timezone=(
                self.calendar.timezone if self.calendar is not None else None
            ),
            calendar_fingerprint=_calendar_fingerprint(self.calendar),
            missing_candle_samples=(),
            unexpected_candle_samples=(),
            reasons=(),
        )
        self.repository.record_sync_manifest(manifest)

        chunks_completed = 0
        bars_received = 0
        source_bars: dict[datetime, Candle] = {}
        chunk_start = start
        while chunk_start <= end:
            chunk_end = min(chunk_start + duration, end)
            candles = self.provider.get_candles(
                symbol,
                timeframe,
                chunk_start,
                chunk_end,
            )
            _validate_provider_candles(
                candles,
                symbol,
                timeframe,
                chunk_start,
                chunk_end,
            )
            self.repository.upsert_candles(candles)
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
        quality_report = analyze_market_data_quality(
            stored,
            self.calendar,
            from_utc=start,
            to_utc=end,
            timeframe=timeframe,
            symbol=symbol,
        )
        persistence_verified = stored == expected
        if not persistence_verified:
            quality_report = replace(
                quality_report,
                status=QualityStatus.FAIL,
                persistence_verified=False,
                reasons=quality_report.reasons
                + (
                    "Stored candle values do not exactly match the fetched source.",
                ),
            )
        else:
            quality_report = replace(
                quality_report,
                persistence_verified=True,
            )

        completed_at = _normalize_utc(self.clock.now_utc(), "clock.now_utc()")
        self.repository.record_sync_manifest(
            replace(
                manifest,
                completed_at_utc=completed_at,
                bars_received=bars_received,
                bars_stored=len(stored),
                expected_candle_count=quality_report.expected_candle_count,
                missing_candle_count=quality_report.missing_candle_count,
                unexpected_candle_count=quality_report.unexpected_candle_count,
                quality_status=quality_report.status.value,
                missing_candle_samples=quality_report.missing_candle_samples,
                unexpected_candle_samples=quality_report.unexpected_candle_samples,
                reasons=quality_report.reasons,
            )
        )
        return MarketDataSyncResult(
            run_id=run_id,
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
        verified_run = self.repository.get_verified_sync_manifest(
            self.source_id,
            symbol,
            timeframe,
            from_utc,
            to_utc,
        )
        if verified_run is None:
            raise ValueError(
                "No passing market-data validation exists for this exact "
                "symbol, timeframe, and UTC range."
            )
        return self.repository.get_candles(
            symbol,
            timeframe,
            from_utc,
            to_utc,
        )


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
    chunk_duration: timedelta,
) -> timedelta:
    if chunk_duration <= timedelta(0):
        raise ValueError("chunk_duration must be greater than zero.")
    if chunk_duration <= timeframe.duration:
        raise ValueError(
            "chunk_duration must be longer than one timeframe to allow safe overlap."
        )
    return chunk_duration


def _calendar_fingerprint(calendar: TradingCalendarConfig | None) -> str | None:
    if calendar is None:
        return None
    canonical = {
        "timezone": calendar.timezone,
        "weekly_sessions": [
            {
                "weekday": session.weekday,
                "open": session.open_time.isoformat(),
                "close": session.close_time.isoformat(),
            }
            for session in sorted(
                calendar.weekly_sessions,
                key=lambda item: (item.weekday, item.open_time),
            )
        ],
        "holidays": sorted(day.isoformat() for day in calendar.holidays),
        "date_overrides": [
            {
                "date": override.day.isoformat(),
                "sessions": [
                    {
                        "open": session.open_time.isoformat(),
                        "close": session.close_time.isoformat(),
                    }
                    for session in sorted(
                        override.sessions,
                        key=lambda item: item.open_time,
                    )
                ],
            }
            for override in sorted(
                calendar.date_overrides,
                key=lambda item: item.day,
            )
        ],
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
