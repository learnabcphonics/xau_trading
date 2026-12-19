from datetime import date, datetime, time, timedelta, timezone

import pytest

from src.market_data import (
    Candle,
    CalendarDateOverride,
    CalendarSession,
    GapClassification,
    QualityStatus,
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
    assert report.status == QualityStatus.INCONCLUSIVE


def test_quality_report_passes_when_actual_opens_match_calendar_grid():
    start = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
    candles = [
        _candle(start + timedelta(minutes=minute))
        for minute in range(3)
    ]

    report = analyze_market_data_quality(
        candles,
        _weekday_calendar(),
        from_utc=start,
        to_utc=start + timedelta(minutes=3),
    )

    assert report.status == QualityStatus.PASS
    assert report.expected_candle_count == 3
    assert report.candle_count == 3
    assert report.missing_candle_count == 0
    assert report.unexpected_candle_count == 0


def test_quality_report_fails_for_missing_expected_candle():
    start = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
    candles = [_candle(start), _candle(start + timedelta(minutes=2))]

    report = analyze_market_data_quality(
        candles,
        _weekday_calendar(),
        from_utc=start,
        to_utc=start + timedelta(minutes=3),
    )

    assert report.status == QualityStatus.FAIL
    assert report.expected_candle_count == 3
    assert report.missing_candle_count == 1
    assert report.missing_candle_samples == (start + timedelta(minutes=1),)


def test_quality_report_detects_missing_range_edges():
    start = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)

    report = analyze_market_data_quality(
        [_candle(start + timedelta(minutes=1))],
        _weekday_calendar(),
        from_utc=start,
        to_utc=start + timedelta(minutes=3),
    )

    assert report.status == QualityStatus.FAIL
    assert report.missing_candle_count == 2
    assert report.missing_candle_samples == (
        start,
        start + timedelta(minutes=2),
    )


def test_quality_report_fails_for_candle_outside_session_grid():
    start = datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)
    candles = [
        _candle(datetime(2026, 12, 21, 8, 59, tzinfo=timezone.utc)),
        _candle(start),
        _candle(start + timedelta(minutes=1)),
    ]

    report = analyze_market_data_quality(
        candles,
        _weekday_calendar(),
        from_utc=datetime(2026, 12, 21, 8, 59, tzinfo=timezone.utc),
        to_utc=start + timedelta(minutes=2),
    )

    assert report.status == QualityStatus.FAIL
    assert report.expected_candle_count == 2
    assert report.unexpected_candle_count == 1
    assert report.unexpected_candle_samples == (
        datetime(2026, 12, 21, 8, 59, tzinfo=timezone.utc),
    )


def test_quality_report_is_inconclusive_without_calendar():
    start = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)

    report = analyze_market_data_quality(
        [_candle(start)],
        from_utc=start,
        to_utc=start + timedelta(minutes=1),
        timeframe=Timeframe.M1,
        symbol="XAUUSD.f",
    )

    assert report.status == QualityStatus.INCONCLUSIVE
    assert report.expected_candle_count is None
    assert report.reasons == ("Broker trading calendar is not configured.",)


def test_quality_report_passes_empty_range_when_session_is_closed():
    start = datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc)

    report = analyze_market_data_quality(
        [],
        _weekday_calendar(),
        from_utc=start,
        to_utc=start + timedelta(minutes=10),
        timeframe=Timeframe.M1,
        symbol="XAUUSD.f",
    )

    assert report.status == QualityStatus.PASS
    assert report.expected_candle_count == 0
    assert report.missing_candle_count == 0


def test_quality_report_uses_date_override_for_early_close():
    day = date(2026, 12, 21)
    calendar = TradingCalendarConfig(
        timezone="UTC",
        weekly_sessions=(
            WeeklySession(
                weekday=0,
                open_time=time(9),
                close_time=time(17),
            ),
        ),
        date_overrides=(
            CalendarDateOverride(
                day=day,
                sessions=(
                    CalendarSession(
                        open_time=time(10),
                        close_time=time(10, 2),
                    ),
                ),
            ),
        ),
    )
    start = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
    candles = [_candle(start), _candle(start + timedelta(minutes=1))]

    report = analyze_market_data_quality(
        candles,
        calendar,
        from_utc=datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc),
        to_utc=start + timedelta(minutes=2),
    )

    assert report.status == QualityStatus.PASS
    assert report.expected_candle_count == 2


def test_quality_report_rejects_ambiguous_dst_session_boundary():
    calendar = TradingCalendarConfig(
        timezone="America/New_York",
        weekly_sessions=(
            WeeklySession(
                weekday=6,
                open_time=time(1),
                close_time=time(3),
            ),
        ),
    )

    with pytest.raises(ValueError, match="ambiguous or does not exist"):
        analyze_market_data_quality(
            [],
            calendar,
            from_utc=datetime(2026, 11, 1, tzinfo=timezone.utc),
            to_utc=datetime(2026, 11, 1, 10, tzinfo=timezone.utc),
            timeframe=Timeframe.M1,
            symbol="XAUUSD.f",
        )
