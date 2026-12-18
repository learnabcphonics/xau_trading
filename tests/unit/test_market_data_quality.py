from datetime import date, datetime, time, timezone

from src.market_data import (
    Candle,
    GapClassification,
    Timeframe,
    TradingCalendarConfig,
    WeeklySession,
    analyze_market_data_quality,
)


def _candle(open_time: datetime) -> Candle:
    return Candle(
        symbol="XAUUSD.f",
        timeframe=Timeframe.M1,
        open_time_utc=open_time,
        open=100.0,
        high=101.0,
        low=99.0,
        close=100.0,
        tick_volume=10,
        spread_points=2,
        real_volume=0,
    )


def _weekday_calendar(
    holidays: frozenset[date] = frozenset(),
) -> TradingCalendarConfig:
    return TradingCalendarConfig(
        timezone="UTC",
        weekly_sessions=tuple(
            WeeklySession(
                weekday=weekday,
                open_time=time(9),
                close_time=time(17),
            )
            for weekday in range(5)
        ),
        holidays=holidays,
    )


def test_quality_report_classifies_weekend_gap_as_scheduled_closure():
    candles = [
        _candle(datetime(2026, 12, 18, 16, 59, tzinfo=timezone.utc)),
        _candle(datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)),
    ]

    report = analyze_market_data_quality(candles, _weekday_calendar())

    assert report.candle_count == 2
    assert report.scheduled_closure_count == 1
    assert report.missing_during_session_count == 0


def test_quality_report_classifies_holiday_gap_as_scheduled_closure():
    candles = [
        _candle(datetime(2026, 12, 21, 16, 59, tzinfo=timezone.utc)),
        _candle(datetime(2026, 12, 23, 9, 0, tzinfo=timezone.utc)),
    ]

    report = analyze_market_data_quality(
        candles,
        _weekday_calendar(frozenset({date(2026, 12, 22)})),
    )

    assert report.scheduled_closure_count == 1
    assert report.missing_during_session_count == 0


def test_quality_report_flags_gap_inside_open_session():
    candles = [
        _candle(datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)),
        _candle(datetime(2026, 12, 21, 10, 3, tzinfo=timezone.utc)),
    ]

    report = analyze_market_data_quality(candles, _weekday_calendar())

    assert report.missing_during_session_count == 1
    assert report.gaps[0].classification == GapClassification.MISSING_DURING_SESSION


def test_quality_report_uses_dst_aware_local_session_times():
    calendar = TradingCalendarConfig(
        timezone="Europe/Helsinki",
        weekly_sessions=(
            WeeklySession(
                weekday=0,
                open_time=time(9),
                close_time=time(17),
            ),
        ),
    )
    candles = [
        _candle(datetime(2026, 3, 30, 5, 59, tzinfo=timezone.utc)),
        _candle(datetime(2026, 3, 30, 6, 1, tzinfo=timezone.utc)),
    ]

    report = analyze_market_data_quality(candles, calendar)

    assert report.missing_during_session_count == 1


def test_quality_report_leaves_gaps_unclassified_without_calendar():
    candles = [
        _candle(datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)),
        _candle(datetime(2026, 12, 21, 10, 3, tzinfo=timezone.utc)),
    ]

    report = analyze_market_data_quality(candles)

    assert not report.calendar_configured
    assert report.unclassified_gap_count == 1


def test_quality_report_handles_empty_history():
    report = analyze_market_data_quality([])

    assert report.candle_count == 0
    assert report.gaps == ()
