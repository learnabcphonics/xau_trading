from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime, time
from typing import Any

from src.market_data import (
    CalendarDateOverride,
    CalendarSession,
    TradingCalendarConfig,
    WeeklySession,
)

from .exceptions import ConfigValidationError


_WEEKDAYS = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}
_CALENDAR_KEYS = {
    "timezone",
    "weekly_sessions",
    "holidays",
    "date_overrides",
}
_SESSION_KEYS = {"weekday", "open", "close"}
_OVERRIDE_KEYS = {"date", "sessions"}
_OVERRIDE_SESSION_KEYS = {"open", "close"}


def parse_market_data_calendar(value: Any) -> TradingCalendarConfig | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise ConfigValidationError("market_data.calendar phải là một object hoặc null.")
    unknown_keys = set(value) - _CALENDAR_KEYS
    if unknown_keys:
        raise ConfigValidationError(
            "Cấu hình market_data.calendar không nhận diện được: "
            + ", ".join(sorted(str(key) for key in unknown_keys))
            + "."
        )

    timezone_name = value.get("timezone")
    if not isinstance(timezone_name, str) or not timezone_name.strip():
        raise ConfigValidationError(
            "market_data.calendar.timezone phải là tên IANA timezone."
        )

    raw_sessions = value.get("weekly_sessions")
    if not isinstance(raw_sessions, Sequence) or isinstance(raw_sessions, str):
        raise ConfigValidationError(
            "market_data.calendar.weekly_sessions phải là một danh sách."
        )
    sessions = tuple(_parse_session(session) for session in raw_sessions)

    raw_holidays = value.get("holidays", [])
    if not isinstance(raw_holidays, Sequence) or isinstance(raw_holidays, str):
        raise ConfigValidationError(
            "market_data.calendar.holidays phải là một danh sách ngày."
        )
    try:
        holidays = frozenset(_parse_date(holiday) for holiday in raw_holidays)
    except ValueError as error:
        raise ConfigValidationError(
            f"market_data.calendar.holidays không hợp lệ: {error}"
        ) from error

    raw_overrides = value.get("date_overrides", [])
    if not isinstance(raw_overrides, Sequence) or isinstance(raw_overrides, str):
        raise ConfigValidationError(
            "market_data.calendar.date_overrides phải là một danh sách."
        )
    try:
        date_overrides = tuple(
            _parse_date_override(item) for item in raw_overrides
        )
    except ValueError as error:
        raise ConfigValidationError(
            f"market_data.calendar.date_overrides không hợp lệ: {error}"
        ) from error

    try:
        return TradingCalendarConfig(
            timezone=timezone_name.strip(),
            weekly_sessions=sessions,
            holidays=holidays,
            date_overrides=date_overrides,
        )
    except ValueError as error:
        raise ConfigValidationError(f"market_data.calendar không hợp lệ: {error}") from error


def _parse_session(value: Any) -> WeeklySession:
    if not isinstance(value, Mapping):
        raise ConfigValidationError(
            "Mỗi market_data.calendar.weekly_sessions item phải là object."
        )
    unknown_keys = set(value) - _SESSION_KEYS
    if unknown_keys:
        raise ConfigValidationError(
            "Cấu hình market_data.calendar session không nhận diện được: "
            + ", ".join(sorted(str(key) for key in unknown_keys))
            + "."
        )
    try:
        weekday = _parse_weekday(value["weekday"])
        open_time = _parse_time(value["open"])
        close_time = _parse_time(value["close"])
        return WeeklySession(
            weekday=weekday,
            open_time=open_time,
            close_time=close_time,
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ConfigValidationError(
            f"market_data.calendar session không hợp lệ: {error}"
        ) from error


def _parse_date_override(value: Any) -> CalendarDateOverride:
    if not isinstance(value, Mapping):
        raise ValueError("Mỗi date override phải là object.")
    unknown_keys = set(value) - _OVERRIDE_KEYS
    if unknown_keys:
        raise ValueError(
            "Date override không nhận diện được: "
            + ", ".join(sorted(str(key) for key in unknown_keys))
            + "."
        )
    if "date" not in value or "sessions" not in value:
        raise ValueError("Date override cần có date và sessions.")
    day = _parse_date(value["date"])
    raw_sessions = value["sessions"]
    if not isinstance(raw_sessions, Sequence) or isinstance(raw_sessions, str):
        raise ValueError("Date override sessions phải là một danh sách.")
    sessions = tuple(_parse_override_session(item) for item in raw_sessions)
    return CalendarDateOverride(day=day, sessions=sessions)


def _parse_override_session(value: Any) -> CalendarSession:
    if not isinstance(value, Mapping):
        raise ValueError("Mỗi override session phải là object.")
    unknown_keys = set(value) - _OVERRIDE_SESSION_KEYS
    if unknown_keys:
        raise ValueError(
            "Override session không nhận diện được: "
            + ", ".join(sorted(str(key) for key in unknown_keys))
            + "."
        )
    try:
        return CalendarSession(
            open_time=_parse_time(value["open"]),
            close_time=_parse_time(value["close"]),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(f"Override session không hợp lệ: {error}") from error


def _parse_weekday(value: Any) -> int:
    if isinstance(value, str):
        weekday = _WEEKDAYS.get(value.strip().lower())
        if weekday is None:
            raise ValueError(f"weekday không hợp lệ: {value!r}.")
        return weekday
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 6:
        return value
    raise ValueError("weekday phải là tên ngày hoặc số từ 0 đến 6.")


def _parse_time(value: Any) -> time:
    if not isinstance(value, str):
        raise ValueError("session time phải có định dạng chuỗi HH:MM.")
    return time.fromisoformat(value)


def _parse_date(value: Any) -> date:
    if isinstance(value, datetime):
        raise ValueError(f"holiday must be a date, not a datetime: {value!r}.")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        return date.fromisoformat(value)
    raise ValueError(f"holiday không hợp lệ: {value!r}.")
