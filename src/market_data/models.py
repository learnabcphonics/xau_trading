from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from enum import Enum
from math import isfinite
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@dataclass(frozen=True)
class MarketDataConfig:
    symbol: str
    price_digits: Optional[int] = None
    sync_chunk_bars: int = 3000
    calendar: Optional[TradingCalendarConfig] = None


@dataclass(frozen=True)
class WeeklySession:
    weekday: int
    open_time: time
    close_time: time

    def __post_init__(self) -> None:
        if (
            isinstance(self.weekday, bool)
            or not isinstance(self.weekday, int)
            or not 0 <= self.weekday <= 6
        ):
            raise ValueError("Session weekday must be an integer from 0 to 6.")
        if not isinstance(self.open_time, time) or not isinstance(self.close_time, time):
            raise ValueError("Session open_time and close_time must be times.")
        if self.open_time.tzinfo is not None or self.close_time.tzinfo is not None:
            raise ValueError("Session times must be local wall-clock times.")
        if self.open_time >= self.close_time:
            raise ValueError("Session open_time must be earlier than close_time.")


@dataclass(frozen=True)
class CalendarSession:
    open_time: time
    close_time: time

    def __post_init__(self) -> None:
        _validate_session_times(self.open_time, self.close_time)


@dataclass(frozen=True)
class CalendarDateOverride:
    day: date
    sessions: tuple[CalendarSession, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.day, date) or isinstance(self.day, datetime):
            raise ValueError("Calendar override day must be a date.")
        object.__setattr__(self, "sessions", tuple(self.sessions))
        if any(not isinstance(session, CalendarSession) for session in self.sessions):
            raise ValueError(
                "Calendar override sessions must contain CalendarSession values."
            )
        _validate_non_overlapping_sessions(self.sessions)


@dataclass(frozen=True)
class TradingCalendarConfig:
    timezone: str
    weekly_sessions: tuple[WeeklySession, ...]
    holidays: frozenset[date] = frozenset()
    date_overrides: tuple[CalendarDateOverride, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.timezone, str) or not self.timezone.strip():
            raise ValueError("Calendar timezone must not be empty.")
        object.__setattr__(self, "weekly_sessions", tuple(self.weekly_sessions))
        object.__setattr__(self, "holidays", frozenset(self.holidays))
        object.__setattr__(self, "date_overrides", tuple(self.date_overrides))
        try:
            ZoneInfo(self.timezone)
        except ZoneInfoNotFoundError as error:
            raise ValueError(
                f"Unknown IANA calendar timezone: {self.timezone}."
            ) from error
        if not self.weekly_sessions:
            raise ValueError("Calendar must define at least one weekly session.")
        if any(not isinstance(session, WeeklySession) for session in self.weekly_sessions):
            raise ValueError("Calendar weekly_sessions must contain WeeklySession values.")
        ordered_sessions = sorted(
            self.weekly_sessions,
            key=lambda session: (session.weekday, session.open_time),
        )
        for previous, current in zip(ordered_sessions, ordered_sessions[1:]):
            if (
                previous.weekday == current.weekday
                and current.open_time < previous.close_time
            ):
                raise ValueError("Calendar sessions must not overlap.")
        if any(
            not isinstance(override, CalendarDateOverride)
            for override in self.date_overrides
        ):
            raise ValueError(
                "Calendar date_overrides must contain CalendarDateOverride values."
            )
        override_dates = [override.day for override in self.date_overrides]
        if len(override_dates) != len(set(override_dates)):
            raise ValueError("Calendar date_overrides must have unique dates.")
        if set(override_dates).intersection(self.holidays):
            raise ValueError(
                "Calendar dates cannot be both holidays and session overrides."
            )
        if any(
            not isinstance(holiday, date) or isinstance(holiday, datetime)
            for holiday in self.holidays
        ):
            raise ValueError("Calendar holidays must be dates.")


def _validate_session_times(open_time: time, close_time: time) -> None:
    if not isinstance(open_time, time) or not isinstance(close_time, time):
        raise ValueError("Session open_time and close_time must be times.")
    if open_time.tzinfo is not None or close_time.tzinfo is not None:
        raise ValueError("Session times must be local wall-clock times.")
    if open_time >= close_time:
        raise ValueError("Session open_time must be earlier than close_time.")


def _validate_non_overlapping_sessions(
    sessions: tuple[CalendarSession, ...],
) -> None:
    ordered = sorted(sessions, key=lambda session: session.open_time)
    for previous, current in zip(ordered, ordered[1:]):
        if current.open_time < previous.close_time:
            raise ValueError("Calendar sessions must not overlap.")


@dataclass(frozen=True)
class MarketDataSyncManifest:
    run_id: str
    source_id: str
    symbol: str
    timeframe: Timeframe
    from_utc: datetime
    to_utc: datetime
    started_at_utc: datetime
    completed_at_utc: datetime
    bars_received: int
    bars_stored: int
    expected_candle_count: int | None
    missing_candle_count: int | None
    unexpected_candle_count: int | None
    quality_status: str
    calendar_timezone: str | None
    calendar_fingerprint: str | None
    missing_candle_samples: tuple[datetime, ...]
    unexpected_candle_samples: tuple[datetime, ...]
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class SymbolInfo:
    symbol: str
    digits: int
    point: float
    tick_size: float
    tick_value: float
    volume_min: float
    volume_max: float
    volume_step: float
    spread_points: int
    bid: float
    ask: float


class Timeframe(str, Enum):
    M1 = "M1"
    M5 = "M5"
    M15 = "M15"
    M30 = "M30"
    H1 = "H1"
    H4 = "H4"

    @property
    def duration(self) -> timedelta:
        seconds = {
            Timeframe.M1: 60,
            Timeframe.M5: 5 * 60,
            Timeframe.M15: 15 * 60,
            Timeframe.M30: 30 * 60,
            Timeframe.H1: 60 * 60,
            Timeframe.H4: 4 * 60 * 60,
        }
        return timedelta(seconds=seconds[self])


@dataclass(frozen=True)
class Candle:
    symbol: str
    timeframe: Timeframe
    open_time_utc: datetime
    open: float
    high: float
    low: float
    close: float
    tick_volume: int
    spread_points: int
    real_volume: int

    def __post_init__(self) -> None:
        if not self.symbol.strip():
            raise ValueError("Candle symbol must not be empty.")
        if not isinstance(self.timeframe, Timeframe):
            raise ValueError("Candle timeframe must be a Timeframe.")
        if (
            self.open_time_utc.tzinfo is None
            or self.open_time_utc.utcoffset() is None
        ):
            raise ValueError("Candle open_time_utc must be timezone-aware.")
        object.__setattr__(
            self,
            "open_time_utc",
            self.open_time_utc.astimezone(timezone.utc),
        )

        prices = (self.open, self.high, self.low, self.close)
        if not all(isfinite(float(price)) for price in prices):
            raise ValueError("Candle prices must be finite.")
        if self.high < max(self.open, self.low, self.close):
            raise ValueError("Candle high must be >= open, low, and close.")
        if self.low > min(self.open, self.high, self.close):
            raise ValueError("Candle low must be <= open, high, and close.")
        if any(
            isinstance(value, bool) or not isinstance(value, int) or value < 0
            for value in (self.tick_volume, self.spread_points, self.real_volume)
        ):
            raise ValueError("Candle volume and spread values must be non-negative integers.")

    @property
    def close_time_utc(self) -> datetime:
        return self.open_time_utc + self.timeframe.duration
