from datetime import datetime, timedelta, timezone
from typing import Optional

UTC = timezone.utc


def ensure_utc(dt: datetime) -> datetime:
    """Chuẩn hóa datetime về aware UTC (naive được coi là UTC)."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def from_unix_seconds_utc(ts: int | float) -> datetime:
    """Chuyển timestamp giây sang aware datetime UTC."""
    return datetime.fromtimestamp(float(ts), tz=UTC)


def from_unix_millis_utc(ts_ms: int | float) -> datetime:
    """Chuyển timestamp mili-giây sang aware datetime UTC."""
    return datetime.fromtimestamp(float(ts_ms) / 1000.0, tz=UTC)


def server_to_utc(server_dt: datetime, server_utc_offset_hours: int) -> datetime:
    """Chuyển thời gian theo giờ server broker sang UTC."""
    naive = server_dt.replace(tzinfo=None)
    server_tz = timezone(timedelta(hours=server_utc_offset_hours))
    return naive.replace(tzinfo=server_tz).astimezone(UTC)


def utc_to_server(utc_dt: datetime, server_utc_offset_hours: int) -> datetime:
    """Chuyển UTC sang thời gian theo giờ server broker."""
    aware_utc = ensure_utc(utc_dt)
    server_tz = timezone(timedelta(hours=server_utc_offset_hours))
    return aware_utc.astimezone(server_tz)


def history_window_utc(
    lookback_days: int = 1,
    forward_minutes: int = 5,
    now_utc: Optional[datetime] = None,
) -> tuple[datetime, datetime]:
    """Tạo khoảng thời gian (from_utc, to_utc) có buffer cho truy vấn lịch sử."""
    anchor = ensure_utc(now_utc) if now_utc is not None else datetime.now(UTC)
    return (
        anchor - timedelta(days=lookback_days),
        anchor + timedelta(minutes=forward_minutes),
    )