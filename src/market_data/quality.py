from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from enum import Enum
from zoneinfo import ZoneInfo

from .models import Candle, TradingCalendarConfig, Timeframe


class GapClassification(str, Enum):
    SCHEDULED_CLOSED = "scheduled_closed"
    MISSING_DURING_SESSION = "missing_during_session"
    UNCLASSIFIED = "unclassified"


@dataclass(frozen=True)
class CandleGap:
    starts_at_utc: datetime
    ends_at_utc: datetime
    classification: GapClassification


@dataclass(frozen=True)
class MarketDataQualityReport:
    symbol: str | None
    timeframe: Timeframe | None
    candle_count: int
    gaps: tuple[CandleGap, ...]
    calendar_configured: bool

    @property
    def scheduled_closure_count(self) -> int:
        return sum(
            gap.classification == GapClassification.SCHEDULED_CLOSED
            for gap in self.gaps
        )

    @property
    def missing_during_session_count(self) -> int:
        return sum(
            gap.classification == GapClassification.MISSING_DURING_SESSION
            for gap in self.gaps
        )

    @property
    def unclassified_gap_count(self) -> int:
        return sum(
            gap.classification == GapClassification.UNCLASSIFIED
            for gap in self.gaps
        )


def analyze_market_data_quality(
    candles: tuple[Candle, ...] | list[Candle],
    calendar: TradingCalendarConfig | None = None,
) -> MarketDataQualityReport:
    """Report inter-candle gaps without changing or filling the source bars."""
    bars = tuple(candles)
    if not bars:
        return MarketDataQualityReport(
            symbol=None,
            timeframe=None,
            candle_count=0,
            gaps=(),
            calendar_configured=calendar is not None,
        )

    first = bars[0]
    gaps: list[CandleGap] = []
    previous: Candle | None = None
    for candle in bars:
        if candle.symbol != first.symbol or candle.timeframe != first.timeframe:
            raise ValueError("Quality report candles must share symbol and timeframe.")
        if previous is not None:
            if candle.open_time_utc < previous.open_time_utc:
                raise ValueError("Quality report candles must be chronological.")
            if candle.open_time_utc < previous.close_time_utc:
                raise ValueError("Quality report candles must not overlap.")
            if candle.open_time_utc > previous.close_time_utc:
                gap_start = previous.close_time_utc
                gap_end = candle.open_time_utc
                gaps.append(
                    CandleGap(
                        starts_at_utc=gap_start,
                        ends_at_utc=gap_end,
                        classification=_classify_gap(
                            gap_start,
                            gap_end,
                            calendar,
                        ),
                    )
                )
        previous = candle

    return MarketDataQualityReport(
        symbol=first.symbol,
        timeframe=first.timeframe,
        candle_count=len(bars),
        gaps=tuple(gaps),
        calendar_configured=calendar is not None,
    )


def _classify_gap(
    gap_start_utc: datetime,
    gap_end_utc: datetime,
    calendar: TradingCalendarConfig | None,
) -> GapClassification:
    if calendar is None:
        return GapClassification.UNCLASSIFIED
    if _has_open_session(gap_start_utc, gap_end_utc, calendar):
        return GapClassification.MISSING_DURING_SESSION
    return GapClassification.SCHEDULED_CLOSED


def _has_open_session(
    gap_start_utc: datetime,
    gap_end_utc: datetime,
    calendar: TradingCalendarConfig,
) -> bool:
    zone = ZoneInfo(calendar.timezone)
    local_start_date = gap_start_utc.astimezone(zone).date() - timedelta(days=1)
    local_end_date = gap_end_utc.astimezone(zone).date()
    current_date = local_start_date

    while current_date <= local_end_date:
        if current_date not in calendar.holidays:
            for session in calendar.weekly_sessions:
                if current_date.weekday() != session.weekday:
                    continue
                session_start = _session_time_utc(
                    current_date,
                    session.open_time,
                    zone,
                )
                session_end = _session_time_utc(
                    current_date,
                    session.close_time,
                    zone,
                )
                if session_start < gap_end_utc and gap_start_utc < session_end:
                    return True
        current_date += timedelta(days=1)
    return False


def _session_time_utc(
    session_date: date,
    session_time: time,
    zone: ZoneInfo,
) -> datetime:
    return datetime.combine(session_date, session_time).replace(
        tzinfo=zone
    ).astimezone(timezone.utc)
