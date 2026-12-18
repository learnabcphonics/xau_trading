from __future__ import annotations

from datetime import datetime, timezone
from operator import index
from typing import Any

from src.core.time import Clock, SystemClock, ensure_utc
from src.core.errors import AdapterError
from src.market_data import Candle, MarketDataProvider, SymbolInfo, Timeframe

from .mt5_session import MT5Session


_HISTORY_SCAN_PAGE_SIZE = 5000


class MT5MarketDataAdapter(MarketDataProvider):
    def __init__(
        self,
        session: MT5Session,
        clock: Clock | None = None,
    ) -> None:
        self._session = session
        self._mt5 = session.api
        self._clock = clock if clock is not None else SystemClock()

    def get_symbol_info(self, symbol: str) -> SymbolInfo:
        if not self._session.is_connected():
            raise AdapterError("MT5 chưa kết nối.")
        if not self._mt5.symbol_select(symbol, True):
            raise AdapterError(f"Không kích hoạt được symbol '{symbol}': {self._mt5.last_error()}")

        info = self._mt5.symbol_info(symbol)
        tick = self._mt5.symbol_info_tick(symbol)
        if info is None or tick is None:
            raise AdapterError(f"Không lấy được symbol_info hoặc tick cho '{symbol}'")

        tick_size = float(info.trade_tick_size)
        tick_value = (
            float(info.trade_tick_value)
            if float(info.trade_tick_value) > 0
            else float(info.trade_contract_size) * tick_size
        )
        digits = int(getattr(info, "digits", 2))

        return SymbolInfo(
            symbol=symbol,
            digits=digits,
            point=float(info.point),
            tick_size=tick_size,
            tick_value=tick_value,
            volume_min=float(info.volume_min),
            volume_max=float(info.volume_max),
            volume_step=float(info.volume_step),
            spread_points=int(info.spread),
            bid=float(tick.bid),
            ask=float(tick.ask),
        )

    def get_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        from_utc: datetime,
        to_utc: datetime,
    ) -> list[Candle]:
        if not symbol.strip():
            raise ValueError("Symbol must not be empty.")
        if not isinstance(timeframe, Timeframe):
            raise ValueError("Timeframe must be a Timeframe.")
        start = _normalize_utc(from_utc, "from_utc")
        end = _normalize_utc(to_utc, "to_utc")
        if start > end:
            raise ValueError("from_utc must be earlier than or equal to to_utc.")
        if not self._session.is_connected():
            raise AdapterError("MT5 chưa kết nối.")
        if not self._mt5.symbol_select(symbol, True):
            raise AdapterError(
                f"Không kích hoạt được symbol '{symbol}': {self._mt5.last_error()}"
            )

        timeframe_constant = self._timeframe_constant(timeframe)
        rates = self._mt5.copy_rates_range(  # type: ignore[attr-defined]
            symbol,
            timeframe_constant,
            start,
            end,
        )
        if rates is None:
            raise AdapterError(
                f"Không thể lấy dữ liệu nến {timeframe.value} cho '{symbol}': "
                f"{self._mt5.last_error()}"  # type: ignore[attr-defined]
            )

        now_utc = ensure_utc(self._clock.now_utc())
        candles: list[Candle] = []
        seen_open_times: set[datetime] = set()
        for rate in rates:
            try:
                open_time = datetime.fromtimestamp(
                    float(rate["time"]),
                    tz=timezone.utc,
                )
                candle = Candle(
                    symbol=symbol,
                    timeframe=timeframe,
                    open_time_utc=open_time,
                    open=float(rate["open"]),
                    high=float(rate["high"]),
                    low=float(rate["low"]),
                    close=float(rate["close"]),
                    tick_volume=_non_negative_integer(rate["tick_volume"], "tick_volume"),
                    spread_points=_non_negative_integer(rate["spread"], "spread"),
                    real_volume=_non_negative_integer(rate["real_volume"], "real_volume"),
                )
            except (KeyError, TypeError, ValueError, OverflowError, OSError) as error:
                raise AdapterError(
                    f"Dữ liệu nến MT5 không hợp lệ cho '{symbol}' ({timeframe.value}): "
                    f"{error}"
                ) from error

            if not start <= candle.open_time_utc <= end:
                continue
            if candle.open_time_utc in seen_open_times:
                raise AdapterError(
                    f"MT5 trả về nến trùng thời điểm mở "
                    f"{candle.open_time_utc.isoformat()} cho '{symbol}'."
                )
            seen_open_times.add(candle.open_time_utc)

            if candle.close_time_utc <= min(end, now_utc):
                candles.append(candle)

        candles.sort(key=lambda item: item.open_time_utc)
        return candles

    def get_oldest_candle_time(
        self,
        symbol: str,
        timeframe: Timeframe,
    ) -> datetime | None:
        if not symbol.strip():
            raise ValueError("Symbol must not be empty.")
        if not isinstance(timeframe, Timeframe):
            raise ValueError("Timeframe must be a Timeframe.")
        if not self._session.is_connected():
            raise AdapterError("MT5 chưa kết nối.")
        if not self._mt5.symbol_select(symbol, True):
            raise AdapterError(
                f"Không kích hoạt được symbol '{symbol}': {self._mt5.last_error()}"
            )

        terminal_info = self._mt5.terminal_info()  # type: ignore[attr-defined]
        if terminal_info is None:
            raise AdapterError(
                f"Không lấy được terminal_info của MT5: "
                f"{self._mt5.last_error()}"  # type: ignore[attr-defined]
            )
        max_bars = _non_negative_integer(
            getattr(terminal_info, "maxbars", _HISTORY_SCAN_PAGE_SIZE),
            "terminal maxbars",
        )
        if max_bars == 0:
            raise AdapterError("MT5 terminal maxbars phải lớn hơn 0.")

        timeframe_constant = self._timeframe_constant(timeframe)
        now_utc = ensure_utc(self._clock.now_utc())
        position = 0
        oldest_open_time: datetime | None = None
        previous_page_oldest: datetime | None = None
        while position < max_bars:
            request_count = min(_HISTORY_SCAN_PAGE_SIZE, max_bars - position)
            rates = self._mt5.copy_rates_from_pos(  # type: ignore[attr-defined]
                symbol,
                timeframe_constant,
                position,
                request_count,
            )
            if rates is None:
                raise AdapterError(
                    f"Không thể dò lịch sử nến {timeframe.value} cho '{symbol}': "
                    f"{self._mt5.last_error()}"  # type: ignore[attr-defined]
                )
            if len(rates) == 0:
                break

            page_times: list[datetime] = []
            try:
                for rate in rates:
                    page_times.append(
                        datetime.fromtimestamp(
                            float(rate["time"]),
                            tz=timezone.utc,
                        )
                    )
            except (KeyError, TypeError, ValueError, OverflowError, OSError) as error:
                raise AdapterError(
                    f"MT5 trả về thời gian nến không hợp lệ khi dò lịch sử "
                    f"{timeframe.value} cho '{symbol}': {error}"
                ) from error

            page_oldest = min(page_times)
            page_newest = max(page_times)
            if previous_page_oldest is not None and page_newest >= previous_page_oldest:
                raise AdapterError(
                    f"MT5 trả về các trang lịch sử không theo thứ tự cho "
                    f"'{symbol}' ({timeframe.value})."
                )
            completed_times = [
                open_time
                for open_time in page_times
                if open_time + timeframe.duration <= now_utc
            ]
            if completed_times:
                page_oldest_completed = min(completed_times)
                oldest_open_time = (
                    page_oldest_completed
                    if oldest_open_time is None
                    else min(oldest_open_time, page_oldest_completed)
                )
            previous_page_oldest = page_oldest
            returned_count = len(rates)
            position += returned_count
            if returned_count < request_count:
                break

        return oldest_open_time

    def _timeframe_constant(self, timeframe: Timeframe) -> int:
        return {
            Timeframe.M1: self._mt5.TIMEFRAME_M1,
            Timeframe.M5: self._mt5.TIMEFRAME_M5,
            Timeframe.M15: self._mt5.TIMEFRAME_M15,
            Timeframe.M30: self._mt5.TIMEFRAME_M30,
            Timeframe.H1: self._mt5.TIMEFRAME_H1,
            Timeframe.H4: self._mt5.TIMEFRAME_H4,
        }[timeframe]


def _normalize_utc(value: datetime, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware.")
    return ensure_utc(value)


def _non_negative_integer(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a non-negative integer.")
    try:
        result = index(value)
    except TypeError as error:
        raise ValueError(f"{name} must be a non-negative integer.") from error
    if result < 0:
        raise ValueError(f"{name} must be a non-negative integer.")
    return result
