from datetime import datetime, timedelta, timezone

import pytest

from src.core.time import (
    UTC,
    SimulationClock,
    SystemClock,
    ensure_utc,
    from_unix_millis_utc,
    from_unix_seconds_utc,
    history_window_utc,
    server_to_utc,
    utc_date_key,
    utc_day_start,
    utc_to_server,
)


def test_ensure_utc_handles_naive_and_offset_aware():
    naive = datetime(2026, 12, 17, 5, 0, 0)
    assert ensure_utc(naive) == datetime(2026, 12, 17, 5, 0, 0, tzinfo=UTC)

    vn_tz = timezone(timedelta(hours=7))
    vn_dt = datetime(2026, 12, 17, 12, 0, 0, tzinfo=vn_tz)
    assert ensure_utc(vn_dt) == datetime(2026, 12, 17, 5, 0, 0, tzinfo=UTC)


def test_system_clock_returns_aware_utc_time():
    now = SystemClock().now_utc()

    assert now.tzinfo == UTC


def test_simulation_clock_advances_forward_and_rejects_backwards():
    start = datetime(2026, 12, 17, 5, tzinfo=UTC)
    clock = SimulationClock(start)
    next_time = start + timedelta(minutes=5)

    assert clock.now_utc() == start
    clock.advance_to(next_time)
    assert clock.now_utc() == next_time

    with pytest.raises(ValueError, match="cannot move backwards"):
        clock.advance_to(start)


def test_ensure_utc_does_not_mutate_input():
    naive = datetime(2026, 12, 17, 5, 0, 0)
    snapshot = naive.replace()

    result = ensure_utc(naive)
    assert result.tzinfo == UTC
    assert naive == snapshot
    assert naive.tzinfo is None


def test_utc_date_helpers_normalize_offset_before_calculating_date():
    vn_tz = timezone(timedelta(hours=7))
    local_dt = datetime(2026, 12, 18, 1, 30, tzinfo=vn_tz)

    assert utc_date_key(local_dt) == "2026-12-17"
    assert utc_day_start(local_dt) == datetime(2026, 12, 17, tzinfo=UTC)


def test_unix_timestamps_to_utc():
    assert from_unix_seconds_utc(1700000000) == datetime.fromtimestamp(1700000000, tz=UTC)
    assert from_unix_millis_utc(1700000000500) == datetime.fromtimestamp(1700000000.5, tz=UTC)


def test_unix_timestamps_edge_cases():
    assert from_unix_seconds_utc(0) == datetime(1970, 1, 1, 0, 0, 0, tzinfo=UTC)
    assert from_unix_millis_utc(0) == datetime(1970, 1, 1, 0, 0, 0, tzinfo=UTC)
    assert from_unix_seconds_utc(1700000000.25) == datetime.fromtimestamp(1700000000.25, tz=UTC)
    assert from_unix_millis_utc(1700000000250) == datetime.fromtimestamp(1700000000.25, tz=UTC)


def test_server_and_utc_roundtrip():
    server_naive = datetime(2026, 12, 17, 7, 0, 0)  # giả sử server UTC+2
    as_utc = server_to_utc(server_naive, server_utc_offset_hours=2)
    assert as_utc == datetime(2026, 12, 17, 5, 0, 0, tzinfo=UTC)

    back_to_server = utc_to_server(as_utc, server_utc_offset_hours=2)
    assert back_to_server.replace(tzinfo=None) == server_naive


def test_server_to_utc_negative_offset_and_aware_input():
    # Giả sử server ở UTC-5: 00:00 giờ server = 05:00 UTC
    server_dt = datetime(2026, 12, 17, 0, 0, 0)
    as_utc = server_to_utc(server_dt, server_utc_offset_hours=-5)
    assert as_utc == datetime(2026, 12, 17, 5, 0, 0, tzinfo=UTC)

    # Nếu truyền server_dt đã có tzinfo, hàm vẫn chuẩn hóa đúng theo logic hiện tại
    aware_other = datetime(2026, 12, 17, 7, 0, 0, tzinfo=timezone(timedelta(hours=7)))
    assert server_to_utc(aware_other, server_utc_offset_hours=2) == datetime(
        2026, 12, 17, 5, 0, 0, tzinfo=UTC
    )


def test_history_window_utc():
    anchor = datetime(2026, 12, 17, 5, 0, 0, tzinfo=UTC)
    start, end = history_window_utc(lookback_days=1, forward_minutes=5, now_utc=anchor)
    assert start == datetime(2026, 12, 16, 5, 0, 0, tzinfo=UTC)
    assert end == datetime(2026, 12, 17, 5, 5, 0, tzinfo=UTC)


def test_history_window_utc_zero_bounds_and_naive_anchor():
    naive_anchor = datetime(2026, 12, 17, 5, 0, 0)
    start, end = history_window_utc(lookback_days=0, forward_minutes=0, now_utc=naive_anchor)
    assert start == datetime(2026, 12, 17, 5, 0, 0, tzinfo=UTC)
    assert end == datetime(2026, 12, 17, 5, 0, 0, tzinfo=UTC)
    assert start.tzinfo == UTC
    assert end.tzinfo == UTC


def test_history_window_uses_injected_clock():
    now = datetime(2026, 12, 17, 5, tzinfo=UTC)
    start, end = history_window_utc(
        lookback_days=1,
        forward_minutes=5,
        clock=SimulationClock(now),
    )

    assert start == now - timedelta(days=1)
    assert end == now + timedelta(minutes=5)