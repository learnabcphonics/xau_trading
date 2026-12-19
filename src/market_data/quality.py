from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from enum import Enum
from typing import Iterator
from zoneinfo import ZoneInfo

from .models import Candle, TradingCalendarConfig, Timeframe


class GapClassification(str, Enum):
    SCHEDULED_CLOSED = "scheduled_closed"
    MISSING_DURING_SESSION = "missing_during_session"
    UNCLASSIFIED = "unclassified"


class QualityStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    INCONCLUSIVE = "INCONCLUSIVE"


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
    status: QualityStatus = QualityStatus.INCONCLUSIVE
    expected_candle_count: int | None = None
    missing_candle_count: int | None = None
    unexpected_candle_count: int | None = None
    missing_candle_samples: tuple[datetime, ...] = ()
    unexpected_candle_samples: tuple[datetime, ...] = ()
    reasons: tuple[str, ...] = ()
    persistence_verified: bool | None = None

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
    from_utc: datetime | None = None,
    to_utc: datetime | None = None,
    timeframe: Timeframe | None = None,
    symbol: str | None = None,
) -> MarketDataQualityReport:
    """Compare stored candles with the schedule expected for a UTC range."""
    bars = tuple(candles)
    if from_utc is not None:
        from_utc = _normalize_utc(from_utc, "from_utc")
    if to_utc is not None:
        to_utc = _normalize_utc(to_utc, "to_utc")
    if from_utc is not None and to_utc is not None and from_utc > to_utc:
        raise ValueError("from_utc must be earlier than or equal to to_utc.")

    first = bars[0] if bars else None
    gaps = _find_gaps(bars, calendar)
    if first is None:
        report_symbol = symbol
    else:
        report_symbol = first.symbol
        timeframe = first.timeframe

    if bars:
        _validate_series_and_order(bars)

    if calendar is None:
        return MarketDataQualityReport(
            symbol=report_symbol,
            timeframe=timeframe,
            candle_count=len(bars),
            gaps=gaps,
            calendar_configured=False,
            reasons=("Broker trading calendar is not configured.",),
        )
    if from_utc is None or to_utc is None:
        return MarketDataQualityReport(
            symbol=report_symbol,
            timeframe=timeframe,
            candle_count=len(bars),
            gaps=gaps,
            calendar_configured=True,
            reasons=("An explicit UTC validation range is required.",),
        )
    if timeframe is None:
        return MarketDataQualityReport(
            symbol=report_symbol,
            timeframe=timeframe,
            candle_count=len(bars),
            gaps=gaps,
            calendar_configured=True,
            reasons=("A timeframe is required to verify expected candles.",),
        )

    expected_opens = _expected_candle_opens(
        from_utc,
        to_utc,
        timeframe,
        calendar,
    )
    missing_count = 0
    unexpected_count = 0
    expected_count = 0
    missing_samples: list[datetime] = []
    unexpected_samples: list[datetime] = []
    actual_opens = iter(candle.open_time_utc for candle in bars)
    actual_open = next(actual_opens, None)

    for expected_open in expected_opens:
        expected_count += 1
        while actual_open is not None and actual_open < expected_open:
            unexpected_count += 1
            if len(unexpected_samples) < 20:
                unexpected_samples.append(actual_open)
            actual_open = next(actual_opens, None)
        if actual_open == expected_open:
            actual_open = next(actual_opens, None)
        else:
            missing_count += 1
            if len(missing_samples) < 20:
                missing_samples.append(expected_open)

    while actual_open is not None:
        unexpected_count += 1
        if len(unexpected_samples) < 20:
            unexpected_samples.append(actual_open)
        actual_open = next(actual_opens, None)

    status = (
        QualityStatus.PASS
        if missing_count == 0 and unexpected_count == 0
        else QualityStatus.FAIL
    )
    reasons: tuple[str, ...] = ()
    if missing_count:
        reasons += (f"{missing_count} expected candle(s) are missing.",)
    if unexpected_count:
        reasons += (f"{unexpected_count} unexpected candle(s) were stored.",)

    return MarketDataQualityReport(
        symbol=symbol,
        timeframe=timeframe,
        candle_count=len(bars),
        gaps=gaps,
        calendar_configured=True,
        status=status,
        expected_candle_count=expected_count,
        missing_candle_count=missing_count,
        unexpected_candle_count=unexpected_count,
        missing_candle_samples=tuple(missing_samples),
        unexpected_candle_samples=tuple(unexpected_samples),
        reasons=reasons,
    )


def _find_gaps(
    bars: tuple[Candle, ...],
    calendar: TradingCalendarConfig | None,
) -> tuple[CandleGap, ...]:
    gaps: list[CandleGap] = []
    previous: Candle | None = None
    for candle in bars:
        if previous is not None:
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
    return tuple(gaps)


def _validate_series_and_order(bars: tuple[Candle, ...]) -> None:
    first = bars[0]
    previous: Candle | None = None
    for candle in bars:
        if candle.symbol != first.symbol or candle.timeframe != first.timeframe:
            raise ValueError("Quality report candles must share symbol and timeframe.")
        if previous is not None and candle.open_time_utc <= previous.open_time_utc:
            raise ValueError(
                "Quality report candles must be strictly chronological and unique."
            )
        previous = candle


def _expected_candle_opens(
    from_utc: datetime,
    to_utc: datetime,
    timeframe: Timeframe,
    calendar: TradingCalendarConfig,
) -> Iterator[datetime]:
    zone = ZoneInfo(calendar.timezone)
    first_date = from_utc.astimezone(zone).date()
    last_date = to_utc.astimezone(zone).date()
    current_date = first_date
    while current_date <= last_date:
        for open_time, close_time in _sessions_for_date(calendar, current_date):
            session_start = _session_time_utc(
                current_date,
                open_time,
                zone,
            )
            session_end = _session_time_utc(
                current_date,
                close_time,
                zone,
            )
            candidate = _ceil_to_timeframe(
                max(session_start, from_utc),
                timeframe.duration,
            )
            while (
                candidate >= session_start
                and candidate + timeframe.duration <= session_end
                and candidate + timeframe.duration <= to_utc
            ):
                if candidate >= from_utc:
                    yield candidate
                candidate += timeframe.duration
        current_date += timedelta(days=1)


def _ceil_to_timeframe(value: datetime, duration: timedelta) -> datetime:
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    delta = value.astimezone(timezone.utc) - epoch
    duration_microseconds = (
        duration.days * 86_400_000_000
        + duration.seconds * 1_000_000
        + duration.microseconds
    )
    delta_microseconds = (
        delta.days * 86_400_000_000
        + delta.seconds * 1_000_000
        + delta.microseconds
    )
    steps = (delta_microseconds + duration_microseconds - 1) // duration_microseconds
    return epoch + steps * duration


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
    local_start_date = gap_start_utc.astimezone(zone).date()
    local_end_date = gap_end_utc.astimezone(zone).date()
    current_date = local_start_date

    while current_date <= local_end_date:
        if current_date not in calendar.holidays:
            for open_time, close_time in _sessions_for_date(calendar, current_date):
                session_start = _session_time_utc(
                    current_date,
                    open_time,
                    zone,
                )
                session_end = _session_time_utc(
                    current_date,
                    close_time,
                    zone,
                )
                if session_start < gap_end_utc and gap_start_utc < session_end:
                    return True
        current_date += timedelta(days=1)
    return False


def _sessions_for_date(
    calendar: TradingCalendarConfig,
    session_date: date,
) -> tuple[tuple[time, time], ...]:
    for override in calendar.date_overrides:
        if override.day == session_date:
            return tuple(
                (session.open_time, session.close_time)
                for session in override.sessions
            )
    if session_date in calendar.holidays:
        return ()
    return tuple(
        (session.open_time, session.close_time)
        for session in calendar.weekly_sessions
        if session.weekday == session_date.weekday()
    )


def _session_time_utc(
    session_date: date,
    session_time: time,
    zone: ZoneInfo,
) -> datetime:
    local_time = datetime.combine(session_date, session_time)
    valid_instants: set[datetime] = set()
    for fold in (0, 1):
        aware_local = local_time.replace(tzinfo=zone, fold=fold)
        utc_time = aware_local.astimezone(timezone.utc)
        if utc_time.astimezone(zone).replace(tzinfo=None) == local_time:
            valid_instants.add(utc_time)
    if len(valid_instants) != 1:
        raise ValueError(
            f"Calendar session time {local_time.isoformat()} is ambiguous or "
            f"does not exist in timezone {zone.key}."
        )
    return next(iter(valid_instants))


def _normalize_utc(value: datetime, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware.")
    return value.astimezone(timezone.utc)
