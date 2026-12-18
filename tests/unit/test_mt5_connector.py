from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import sys
import types
from types import SimpleNamespace
from typing import Any

import pytest

from src.core.adapters import MT5Connector
from src.core.errors import AdapterError
from src.core.time import SimulationClock
from src.execution import (
    AccountTradeMode,
    ExecutionProvider,
    OrderSide,
    TradeIntent,
)
from src.market_data import MarketDataProvider
from src.market_data import Candle, Timeframe
import src.core.adapters.mt5_execution as mt5_execution_module
import src.core.adapters.mt5_market_data as mt5_market_data_module
import src.core.adapters.mt5_session as mt5_session_module

@dataclass
class _DummyAccount:
    balance: float = 1000.0
    equity: float = 995.88
    margin_free: float | None = 900.0
    login: int = 123
    server: str = "demo"
    trade_mode: int = 0


@dataclass
class _DummySymbolInfo:
    digits: int = 2
    point: float = 0.01
    trade_tick_size: float = 0.01
    trade_tick_value: float = 1.0
    trade_contract_size: float = 100.0
    volume_min: float = 0.01
    volume_max: float = 20.0
    volume_step: float = 0.01
    spread: int = 47
    trade_stops_level: int = 10
    filling_mode: int = 2  # IOC


@dataclass
class _DummyTick:
    bid: float = 3680.00
    ask: float = 3680.47
    time_msc: int = 0


@dataclass
class _DummyPosition:
    ticket: int
    identifier: int
    symbol: str
    type: int
    volume: float
    price_open: float
    sl: float
    tp: float
    magic: int
    comment: str


@dataclass
class _DummyDeal:
    ticket: int
    position_id: int
    symbol: str
    magic: int
    entry: int
    profit: float
    swap: float
    commission: float
    time_msc: int
    time: int = 0


@dataclass
class _DummyOrderResult:
    retcode: int
    order: int
    price: float
    comment: str


class _FakeMT5Module:
    ACCOUNT_TRADE_MODE_DEMO = 0
    ACCOUNT_TRADE_MODE_CONTEST = 1
    ACCOUNT_TRADE_MODE_REAL = 2
    TRADE_ACTION_DEAL = 1
    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1
    ORDER_TIME_GTC = 0
    ORDER_FILLING_FOK = 0
    ORDER_FILLING_IOC = 1
    ORDER_FILLING_RETURN = 2
    TRADE_RETCODE_DONE = 10009
    TRADE_RETCODE_DONE_PARTIAL = 10010
    TRADE_RETCODE_INVALID_FILL = 10030
    POSITION_TYPE_BUY = 0
    POSITION_TYPE_SELL = 1
    DEAL_ENTRY_IN = 0
    DEAL_ENTRY_OUT = 1
    DEAL_ENTRY_INOUT = 2
    TIMEFRAME_M1 = 1
    TIMEFRAME_M5 = 5
    TIMEFRAME_M15 = 15
    TIMEFRAME_M30 = 30
    TIMEFRAME_H1 = 60
    TIMEFRAME_H4 = 240
    TIMEFRAME_D1 = 1440
    TIMEFRAME_W1 = 10080

    def __init__(self) -> None:
        self.connected = False
        self.initialize_calls = 0
        self.shutdown_calls = 0
        self.sent_requests: list[dict[str, Any]] = []
        self.positions: list[_DummyPosition] = []
        self.positions_error = False
        self.deals: list[_DummyDeal] = []
        self.history_range_deals: list[_DummyDeal] | None = None
        self.fail_first_fill = False
        self.partial_fill = False
        self.account = _DummyAccount()
        self.margin_result: float | None = 250.0
        self.margin_calculations: list[tuple[int, str, float, float]] = []
        self.history_query_ranges: list[tuple[datetime, datetime]] = []
        self.history_position_queries: list[int] = []
        self.rate_position_requests: list[tuple[str, int, int, int]] = []
        self.tick_time_msc = 0
        self.tick_time_increment_msc = 0
        self.symbol_digits = 2
        self.rates: list[dict[str, Any]] | None = []
        self.rates_requests: list[tuple[str, int, datetime, datetime]] = []
        self.maxbars = 100_000

    def initialize(self, **kwargs: Any) -> bool:
        self.initialize_calls += 1
        self.connected = True
        return True

    def shutdown(self) -> None:
        self.shutdown_calls += 1
        self.connected = False

    def terminal_info(self) -> object | None:
        return SimpleNamespace(maxbars=self.maxbars) if self.connected else None

    def last_error(self) -> tuple[int, str]:
        return (1, "positions unavailable") if self.positions_error else (0, "No error")

    def account_info(self) -> _DummyAccount:
        return self.account

    def symbol_select(self, symbol: str, enable: bool) -> bool:
        return True

    def symbol_info(self, symbol: str) -> _DummySymbolInfo:
        return _DummySymbolInfo(digits=self.symbol_digits)

    def symbol_info_tick(self, symbol: str) -> _DummyTick:
        tick_time_msc = self.tick_time_msc
        self.tick_time_msc += self.tick_time_increment_msc
        return _DummyTick(time_msc=tick_time_msc)

    def copy_rates_range(
        self,
        symbol: str,
        timeframe: int,
        date_from: datetime,
        date_to: datetime,
    ) -> list[dict[str, Any]] | None:
        self.rates_requests.append((symbol, timeframe, date_from, date_to))
        return self.rates

    def copy_rates_from_pos(
        self,
        symbol: str,
        timeframe: int,
        start_pos: int,
        count: int,
    ) -> list[dict[str, Any]] | None:
        self.rate_position_requests.append(
            (symbol, timeframe, start_pos, count)
        )
        if self.rates is None:
            return None
        newest_first = sorted(
            self.rates,
            key=lambda rate: rate["time"],
            reverse=True,
        )
        page = newest_first[start_pos : start_pos + count]
        return list(reversed(page))

    def positions_get(
        self,
        symbol: str | None = None,
        ticket: int | None = None,
    ) -> list[_DummyPosition] | None:
        if self.positions_error:
            return None
        items = self.positions
        if ticket is not None:
            return [p for p in items if p.ticket == ticket]
        if symbol is not None:
            return [p for p in items if p.symbol == symbol]
        return list(items)

    def history_deals_get(
        self,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        position: int | None = None,
    ) -> list[_DummyDeal]:
        if position is not None:
            self.history_position_queries.append(position)
            return [deal for deal in self.deals if deal.position_id == position]
        assert date_from is not None and date_to is not None
        self.history_query_ranges.append((date_from, date_to))
        if self.history_range_deals is not None:
            return list(self.history_range_deals)
        return list(self.deals)

    def order_calc_margin(
        self,
        order_type: int,
        symbol: str,
        volume: float,
        price: float,
    ) -> float | None:
        self.margin_calculations.append((order_type, symbol, volume, price))
        return self.margin_result

    def order_send(self, request: dict[str, Any]) -> _DummyOrderResult:
        self.sent_requests.append(dict(request))
        if self.fail_first_fill and len(self.sent_requests) == 1:
            return _DummyOrderResult(
                retcode=self.TRADE_RETCODE_INVALID_FILL,
                order=0,
                price=0.0,
                comment="Invalid fill",
            )
        return _DummyOrderResult(
            retcode=(
                self.TRADE_RETCODE_DONE_PARTIAL
                if self.partial_fill
                else self.TRADE_RETCODE_DONE
            ),
            order=999001,
            price=float(request["price"]),
            comment="Request executed",
        )


@pytest.fixture
def fake_mt5(monkeypatch: pytest.MonkeyPatch) -> _FakeMT5Module:
    fake = _FakeMT5Module()
    mod = types.ModuleType("MetaTrader5")
    for attr in dir(fake):
        if not attr.startswith("__"):
            setattr(mod, attr, getattr(fake, attr))
    mod.initialize = fake.initialize  # type: ignore[attr-defined]
    mod.shutdown = fake.shutdown  # type: ignore[attr-defined]
    mod.terminal_info = fake.terminal_info  # type: ignore[attr-defined]
    mod.last_error = fake.last_error  # type: ignore[attr-defined]
    mod.account_info = fake.account_info  # type: ignore[attr-defined]
    mod.symbol_select = fake.symbol_select  # type: ignore[attr-defined]
    mod.symbol_info = fake.symbol_info  # type: ignore[attr-defined]
    mod.symbol_info_tick = fake.symbol_info_tick  # type: ignore[attr-defined]
    mod.copy_rates_range = fake.copy_rates_range  # type: ignore[attr-defined]
    mod.positions_get = fake.positions_get  # type: ignore[attr-defined]
    mod.history_deals_get = fake.history_deals_get  # type: ignore[attr-defined]
    mod.order_calc_margin = fake.order_calc_margin  # type: ignore[attr-defined]
    mod.order_send = fake.order_send  # type: ignore[attr-defined]

    monkeypatch.setattr(mt5_session_module, "mt5", mod)
    return fake


def test_connect_and_metrics_and_symbol(fake_mt5: _FakeMT5Module) -> None:
    conn = MT5Connector()
    assert conn.connect() is True
    assert fake_mt5.initialize_calls == 1
    assert conn.is_connected() is True
    assert conn.get_account_metrics() == (1000.0, 995.88)
    assert conn.get_free_margin() == 900.0
    assert conn.get_account_trading_info().trade_mode == AccountTradeMode.DEMO

    provider: MarketDataProvider = conn
    spec = provider.get_symbol_info("XAUUSD.f")
    assert spec.digits == 2
    assert spec.bid == 3680.00
    assert spec.ask == 3680.47

    conn.shutdown()
    assert fake_mt5.shutdown_calls == 1
    assert conn.is_connected() is False


def test_connect_is_idempotent_for_an_active_session(fake_mt5: _FakeMT5Module) -> None:
    conn = MT5Connector()

    assert conn.connect() is True
    assert conn.connect() is True
    assert fake_mt5.initialize_calls == 1


def test_shutdown_clears_session_state_when_mt5_shutdown_raises(
    fake_mt5: _FakeMT5Module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = MT5Connector()
    assert conn.connect() is True

    def fail_shutdown() -> None:
        raise RuntimeError("shutdown failed")

    monkeypatch.setattr(mt5_session_module.mt5, "shutdown", fail_shutdown)
    with pytest.raises(RuntimeError, match="shutdown failed"):
        conn.shutdown()

    assert conn.is_connected() is False


def test_market_data_preserves_zero_digit_precision(
    fake_mt5: _FakeMT5Module,
) -> None:
    fake_mt5.symbol_digits = 0
    conn = MT5Connector()
    assert conn.connect() is True

    assert conn.get_symbol_info("INDEX").digits == 0


def _rate(open_time: datetime, price: float = 100.0) -> dict[str, Any]:
    return {
        "time": int(open_time.timestamp()),
        "open": price,
        "high": price + 1,
        "low": price - 1,
        "close": price + 0.5,
        "tick_volume": 10,
        "spread": 2,
        "real_volume": 0,
    }


def test_get_candles_normalizes_utc_sorts_and_excludes_incomplete_bar(
    fake_mt5: _FakeMT5Module,
) -> None:
    now_utc = datetime(2026, 12, 18, 0, 2, 30, tzinfo=timezone.utc)
    clock = SimulationClock(now_utc)
    fake_mt5.rates = [
        _rate(datetime(2026, 12, 18, 0, 2, tzinfo=timezone.utc)),
        _rate(datetime(2026, 12, 18, 0, 1, tzinfo=timezone.utc)),
        _rate(datetime(2026, 12, 18, 0, 0, tzinfo=timezone.utc)),
    ]
    conn = MT5Connector(clock=clock)
    assert conn.connect() is True
    start = datetime(2026, 12, 18, 2, 0, tzinfo=timezone(timedelta(hours=2)))
    end = datetime(2026, 12, 18, 2, 3, tzinfo=timezone(timedelta(hours=2)))

    candles = conn.get_candles("XAUUSD.f", Timeframe.M1, start, end)

    assert [candle.open_time_utc for candle in candles] == [
        datetime(2026, 12, 18, 0, 0, tzinfo=timezone.utc),
        datetime(2026, 12, 18, 0, 1, tzinfo=timezone.utc),
    ]
    assert all(isinstance(candle, Candle) for candle in candles)
    assert fake_mt5.rates_requests == [
        (
            "XAUUSD.f",
            fake_mt5.TIMEFRAME_M1,
            datetime(2026, 12, 18, 0, 0, tzinfo=timezone.utc),
            datetime(2026, 12, 18, 0, 3, tzinfo=timezone.utc),
        )
    ]
    conn.shutdown()


def test_get_candles_returns_empty_when_mt5_has_no_history(
    fake_mt5: _FakeMT5Module,
) -> None:
    fake_mt5.rates = []
    conn = MT5Connector(
        clock=SimulationClock(datetime(2026, 12, 18, tzinfo=timezone.utc))
    )
    assert conn.connect() is True

    candles = conn.get_candles(
        "XAUUSD.f",
        Timeframe.M5,
        datetime(2026, 12, 17, tzinfo=timezone.utc),
        datetime(2026, 12, 18, tzinfo=timezone.utc),
    )

    assert candles == []
    conn.shutdown()


def test_get_oldest_candle_time_scans_mt5_history_in_bounded_pages(
    fake_mt5: _FakeMT5Module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mt5_market_data_module, "_HISTORY_SCAN_PAGE_SIZE", 2)
    open_times = [
        datetime(2026, 12, 18, minute, tzinfo=timezone.utc)
        for minute in range(5)
    ]
    fake_mt5.rates = [_rate(open_time) for open_time in open_times]
    fake_mt5.maxbars = 10
    conn = MT5Connector(
        clock=SimulationClock(open_times[-1] + timedelta(minutes=1))
    )
    assert conn.connect() is True

    oldest = conn.get_oldest_candle_time("XAUUSD.f", Timeframe.M1)

    assert oldest == open_times[0]
    assert fake_mt5.rate_position_requests == [
        ("XAUUSD.f", fake_mt5.TIMEFRAME_M1, 0, 2),
        ("XAUUSD.f", fake_mt5.TIMEFRAME_M1, 2, 2),
        ("XAUUSD.f", fake_mt5.TIMEFRAME_M1, 4, 2),
    ]
    conn.shutdown()


def test_get_oldest_candle_time_returns_none_if_only_the_current_bar_exists(
    fake_mt5: _FakeMT5Module,
) -> None:
    current_open = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
    fake_mt5.rates = [_rate(current_open)]
    conn = MT5Connector(clock=SimulationClock(current_open + timedelta(seconds=30)))
    assert conn.connect() is True

    assert conn.get_oldest_candle_time("XAUUSD.f", Timeframe.M1) is None
    conn.shutdown()


def test_get_oldest_candle_time_raises_when_mt5_query_fails(
    fake_mt5: _FakeMT5Module,
) -> None:
    fake_mt5.rates = None
    conn = MT5Connector()
    assert conn.connect() is True

    with pytest.raises(AdapterError, match="Không thể dò lịch sử nến"):
        conn.get_oldest_candle_time("XAUUSD.f", Timeframe.M1)
    conn.shutdown()


def test_get_candles_preserves_market_gaps_without_filling_them(
    fake_mt5: _FakeMT5Module,
) -> None:
    fake_mt5.rates = [
        _rate(datetime(2026, 12, 18, 0, 0, tzinfo=timezone.utc)),
        _rate(datetime(2026, 12, 18, 0, 5, tzinfo=timezone.utc)),
    ]
    conn = MT5Connector(
        clock=SimulationClock(datetime(2026, 12, 18, 1, tzinfo=timezone.utc))
    )
    assert conn.connect() is True

    candles = conn.get_candles(
        "XAUUSD.f",
        Timeframe.M1,
        datetime(2026, 12, 18, tzinfo=timezone.utc),
        datetime(2026, 12, 18, 0, 10, tzinfo=timezone.utc),
    )

    assert [candle.open_time_utc.minute for candle in candles] == [0, 5]
    conn.shutdown()


def test_get_candles_excludes_bar_not_closed_by_query_end(
    fake_mt5: _FakeMT5Module,
) -> None:
    fake_mt5.rates = [
        _rate(datetime(2026, 12, 18, 0, 0, tzinfo=timezone.utc)),
        _rate(datetime(2026, 12, 18, 0, 1, tzinfo=timezone.utc)),
    ]
    conn = MT5Connector(
        clock=SimulationClock(datetime(2026, 12, 18, 1, tzinfo=timezone.utc))
    )
    assert conn.connect() is True

    candles = conn.get_candles(
        "XAUUSD.f",
        Timeframe.M1,
        datetime(2026, 12, 18, tzinfo=timezone.utc),
        datetime(2026, 12, 18, 0, 1, tzinfo=timezone.utc),
    )

    assert [candle.open_time_utc for candle in candles] == [
        datetime(2026, 12, 18, tzinfo=timezone.utc)
    ]
    conn.shutdown()


def test_get_candles_raises_when_mt5_history_query_fails(
    fake_mt5: _FakeMT5Module,
) -> None:
    fake_mt5.rates = None
    conn = MT5Connector()
    assert conn.connect() is True

    with pytest.raises(AdapterError, match="Không thể lấy dữ liệu nến"):
        conn.get_candles(
            "XAUUSD.f",
            Timeframe.M1,
            datetime(2026, 12, 17, tzinfo=timezone.utc),
            datetime(2026, 12, 18, tzinfo=timezone.utc),
        )
    conn.shutdown()


def test_get_candles_rejects_duplicate_bar_times(
    fake_mt5: _FakeMT5Module,
) -> None:
    open_time = datetime(2026, 12, 18, tzinfo=timezone.utc)
    fake_mt5.rates = [_rate(open_time), _rate(open_time)]
    conn = MT5Connector(
        clock=SimulationClock(datetime(2026, 12, 18, 1, tzinfo=timezone.utc))
    )
    assert conn.connect() is True

    with pytest.raises(AdapterError, match="nến trùng thời điểm mở"):
        conn.get_candles(
            "XAUUSD.f",
            Timeframe.M1,
            open_time,
            datetime(2026, 12, 18, 0, 5, tzinfo=timezone.utc),
        )
    conn.shutdown()


def test_get_candles_rejects_invalid_ohlc_data(
    fake_mt5: _FakeMT5Module,
) -> None:
    invalid_rate = _rate(datetime(2026, 12, 18, tzinfo=timezone.utc))
    invalid_rate["high"] = 99
    fake_mt5.rates = [invalid_rate]
    conn = MT5Connector(
        clock=SimulationClock(datetime(2026, 12, 18, 1, tzinfo=timezone.utc))
    )
    assert conn.connect() is True

    with pytest.raises(AdapterError, match="Dữ liệu nến MT5 không hợp lệ"):
        conn.get_candles(
            "XAUUSD.f",
            Timeframe.M1,
            datetime(2026, 12, 18, tzinfo=timezone.utc),
            datetime(2026, 12, 18, 0, 5, tzinfo=timezone.utc),
        )
    conn.shutdown()


def test_get_candles_rejects_fractional_volume(
    fake_mt5: _FakeMT5Module,
) -> None:
    invalid_rate = _rate(datetime(2026, 12, 18, tzinfo=timezone.utc))
    invalid_rate["tick_volume"] = 1.5
    fake_mt5.rates = [invalid_rate]
    conn = MT5Connector(
        clock=SimulationClock(datetime(2026, 12, 18, 1, tzinfo=timezone.utc))
    )
    assert conn.connect() is True

    with pytest.raises(AdapterError, match="tick_volume must be a non-negative integer"):
        conn.get_candles(
            "XAUUSD.f",
            Timeframe.M1,
            datetime(2026, 12, 18, tzinfo=timezone.utc),
            datetime(2026, 12, 18, 0, 5, tzinfo=timezone.utc),
        )
    conn.shutdown()


@pytest.mark.parametrize(
    ("side", "expected_order_type"),
    [(OrderSide.BUY, 0), (OrderSide.SELL, 1)],
)
def test_calculate_required_margin_uses_mt5_and_side(
    fake_mt5: _FakeMT5Module,
    side: OrderSide,
    expected_order_type: int,
) -> None:
    conn = MT5Connector()
    conn.connect()
    intent = TradeIntent(
        symbol="XAUUSD.f",
        side=side,
        entry_price=3680.47,
        stop_loss=3678.47,
    )

    required_margin = conn.calculate_required_margin(intent, volume=0.25)

    assert required_margin == 250.0
    assert fake_mt5.margin_calculations == [
        (expected_order_type, "XAUUSD.f", 0.25, 3680.47)
    ]
    assert fake_mt5.sent_requests == []
    conn.shutdown()


def test_margin_methods_fail_when_mt5_cannot_supply_required_values(
    fake_mt5: _FakeMT5Module,
) -> None:
    conn = MT5Connector()
    conn.connect()
    intent = TradeIntent(
        symbol="XAUUSD.f",
        side=OrderSide.BUY,
        entry_price=3680.47,
        stop_loss=3678.47,
    )

    fake_mt5.account.margin_free = None
    with pytest.raises(RuntimeError, match="free margin hợp lệ"):
        conn.get_free_margin()

    fake_mt5.margin_result = None
    with pytest.raises(RuntimeError, match="không tính được margin"):
        conn.calculate_required_margin(intent, volume=0.25)
    conn.shutdown()


def test_send_market_order_clamps_sl_and_retries_filling(fake_mt5: _FakeMT5Module) -> None:
    fake_mt5.fail_first_fill = True
    conn = MT5Connector(login=123, server="demo")
    conn.connect()

    # stops_level=10, point=0.01 -> min distance = 12 points = 0.12; sl=3680.45 quá gần ask=3680.47
    intent = TradeIntent(
        symbol="XAUUSD.f",
        side=OrderSide.BUY,
        entry_price=3680.47,
        stop_loss=3680.45,
        take_profit=3685.00,
    )
    executor: ExecutionProvider = conn
    res = executor.send_market_order(intent=intent, lot=0.02, magic=202612)

    assert res.success is True
    assert res.retcode == 10009
    assert len(fake_mt5.sent_requests) == 2
    assert float(fake_mt5.sent_requests[-1]["sl"]) <= 3680.35


def test_send_market_order_treats_partial_fill_as_accepted(
    fake_mt5: _FakeMT5Module,
) -> None:
    fake_mt5.partial_fill = True
    conn = MT5Connector(login=123, server="demo")
    conn.connect()
    intent = TradeIntent(
        symbol="XAUUSD.f",
        side=OrderSide.BUY,
        entry_price=3680.47,
        stop_loss=3678.47,
    )

    result = conn.send_market_order(intent=intent, lot=0.01, magic=202612)

    assert result.success is True
    assert result.retcode == fake_mt5.TRADE_RETCODE_DONE_PARTIAL
    conn.shutdown()


def test_get_open_positions_raises_when_mt5_query_fails(
    fake_mt5: _FakeMT5Module,
) -> None:
    fake_mt5.positions_error = True
    conn = MT5Connector()
    conn.connect()

    with pytest.raises(AdapterError, match="positions unavailable"):
        conn.get_open_positions(magic=202612)
    conn.shutdown()


def test_send_market_order_blocks_real_account_without_opt_in(
    fake_mt5: _FakeMT5Module,
) -> None:
    fake_mt5.account.trade_mode = fake_mt5.ACCOUNT_TRADE_MODE_REAL
    conn = MT5Connector(login=123, server="demo")
    conn.connect()
    intent = TradeIntent(
        symbol="XAUUSD.f",
        side=OrderSide.BUY,
        entry_price=3680.47,
        stop_loss=3678.47,
    )

    result = conn.send_market_order(intent=intent, lot=0.01, magic=202612)

    assert result.success is False
    assert result.retcode == -5
    assert "ALLOW_LIVE_TRADING=true" in result.message
    assert fake_mt5.sent_requests == []


def test_send_market_order_allows_real_account_with_explicit_opt_in(
    fake_mt5: _FakeMT5Module,
) -> None:
    fake_mt5.account.trade_mode = fake_mt5.ACCOUNT_TRADE_MODE_REAL
    conn = MT5Connector(login=123, server="demo", allow_live_trading=True)
    conn.connect()
    intent = TradeIntent(
        symbol="XAUUSD.f",
        side=OrderSide.BUY,
        entry_price=3680.47,
        stop_loss=3678.47,
    )

    result = conn.send_market_order(intent=intent, lot=0.01, magic=202612)

    assert result.success is True
    assert len(fake_mt5.sent_requests) == 1


def test_send_market_order_requires_account_identity_match(
    fake_mt5: _FakeMT5Module,
) -> None:
    conn = MT5Connector(login=456, server="demo")
    conn.connect()
    intent = TradeIntent(
        symbol="XAUUSD.f",
        side=OrderSide.BUY,
        entry_price=3680.47,
        stop_loss=3678.47,
    )

    result = conn.send_market_order(intent=intent, lot=0.01, magic=202612)

    assert result.success is False
    assert "login không khớp" in result.message
    assert fake_mt5.sent_requests == []


def test_open_and_close_positions_by_ticket_and_magic(fake_mt5: _FakeMT5Module) -> None:
    fake_mt5.positions = [
        _DummyPosition(101, 5001, "XAUUSD.f", 0, 0.02, 3680.0, 3678.0, 3684.0, 202612, "bot"),
        _DummyPosition(102, 5002, "XAUUSD.f", 1, 0.01, 3681.0, 3683.0, 3677.0, 202612, "bot"),
        _DummyPosition(103, 5003, "XAUUSD.f", 0, 0.05, 3679.0, 3677.0, 3683.0, 999999, "other"),
    ]
    conn = MT5Connector()
    conn.connect()

    bot_open = conn.get_open_positions(symbol="XAUUSD.f", magic=202612)
    assert [p.ticket for p in bot_open] == [101, 102]

    close_one = conn.close_position_by_ticket(101)
    assert close_one.success is True
    assert close_one.ticket == 101

    close_bot_all = conn.close_positions_by_magic(magic=202612, symbol="XAUUSD.f")
    assert len(close_bot_all) == 2
    assert all(r.success for r in close_bot_all)


def test_get_closed_positions_by_magic_groups_partial_exits(fake_mt5: _FakeMT5Module) -> None:
    now_msc = int(datetime.now(timezone.utc).timestamp() * 1000)
    fake_mt5.deals = [
        # Vị thế 7001 đóng 2 phần (tổng -4.12)
        _DummyDeal(1, 7001, "XAUUSD.f", 202612, 1, -2.00, -0.10, -0.02, now_msc - 2000),
        _DummyDeal(2, 7001, "XAUUSD.f", 202612, 1, -2.00, 0.0, 0.0, now_msc - 1000),
        # Magic khác phải bị bỏ qua
        _DummyDeal(3, 7002, "XAUUSD.f", 111111, 1, -50.0, 0.0, 0.0, now_msc - 500),
        # Deal mở (DEAL_ENTRY_IN) phải bị bỏ qua
        _DummyDeal(4, 7003, "XAUUSD.f", 202612, 0, 0.0, 0.0, 0.0, now_msc - 200),
    ]
    conn = MT5Connector()
    conn.connect()

    closed = conn.get_closed_positions_by_magic(
        magic=202612,
        from_utc=datetime.now(timezone.utc) - timedelta(hours=1),
        symbol="XAUUSD.f",
    )
    assert len(closed) == 1
    assert closed[0].position_id == 7001
    assert closed[0].net_pnl == -4.12


def test_closed_deal_magic_is_resolved_when_open_deal_is_outside_query_window(
    fake_mt5: _FakeMT5Module,
) -> None:
    now_msc = int(datetime.now(timezone.utc).timestamp() * 1000)
    opening = _DummyDeal(
        1, 7001, "XAUUSD.f", 202612, 0, 0.0, 0.0, 0.0, now_msc - 86_400_000
    )
    closing = _DummyDeal(
        2, 7001, "XAUUSD.f", 0, 1, -3.0, 0.0, 0.0, now_msc - 1000
    )
    fake_mt5.deals = [opening, closing]
    fake_mt5.history_range_deals = [closing]
    conn = MT5Connector()
    conn.connect()

    closed = conn.get_closed_positions_by_magic(
        magic=202612,
        from_utc=datetime.now(timezone.utc) - timedelta(hours=1),
    )

    assert len(closed) == 1
    assert closed[0].position_id == 7001
    assert closed[0].net_pnl == -3.0
    assert fake_mt5.history_position_queries == [7001]
    conn.shutdown()


def test_closed_history_uses_server_clock_and_normalizes_close_time(
    fake_mt5: _FakeMT5Module,
) -> None:
    now = datetime(2026, 12, 17, 5, tzinfo=timezone.utc)
    clock = SimulationClock(now)
    offset = timedelta(hours=2)
    fake_mt5.tick_time_msc = int((now + offset).timestamp() * 1000)
    fake_mt5.tick_time_increment_msc = 1000
    close_time_msc = int((now - timedelta(minutes=5) + offset).timestamp() * 1000)
    fake_mt5.deals = [
        _DummyDeal(
            1,
            7001,
            "XAUUSD.f",
            202612,
            1,
            -1.0,
            0.0,
            0.0,
            close_time_msc,
        )
    ]
    conn = MT5Connector(history_reference_symbol="XAUUSD.f", clock=clock)
    conn.connect()

    closed = conn.get_closed_positions_by_magic(
        magic=202612,
        from_utc=now - timedelta(hours=1),
        to_utc=now + timedelta(minutes=5),
    )

    query_start, query_end = fake_mt5.history_query_ranges[0]
    assert abs(
        query_start.timestamp() - (now - timedelta(hours=1) + offset).timestamp()
    ) < 0.1
    assert abs(
        query_end.timestamp() - (now + timedelta(minutes=5) + offset).timestamp()
    ) < 0.1
    assert len(closed) == 1
    assert closed[0].close_time_msc == pytest.approx(
        int((now - timedelta(minutes=5)).timestamp() * 1000),
        abs=1000,
    )
    conn.shutdown()


def test_closed_history_fails_closed_when_reference_tick_does_not_advance(
    fake_mt5: _FakeMT5Module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_mt5.tick_time_msc = int(
        (datetime.now(timezone.utc) - timedelta(hours=1)).timestamp() * 1000
    )
    monkeypatch.setattr(mt5_execution_module.time, "sleep", lambda _seconds: None)
    conn = MT5Connector(history_reference_symbol="XAUUSD.f")
    conn.connect()

    with pytest.raises(RuntimeError, match="không tiến triển"):
        conn.get_closed_positions_by_magic(
            magic=202612,
            from_utc=datetime.now(timezone.utc) - timedelta(days=1),
        )
    assert fake_mt5.history_query_ranges == []
    conn.shutdown()


def test_closed_history_waits_for_a_later_reference_tick(
    fake_mt5: _FakeMT5Module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 12, 17, 5, tzinfo=timezone.utc)
    clock = SimulationClock(now)
    offset = timedelta(hours=2)
    fake_mt5.tick_time_msc = int((now + offset).timestamp() * 1000)
    sleep_calls = 0

    def advance_tick_after_delay(_seconds: float) -> None:
        nonlocal sleep_calls
        sleep_calls += 1
        if sleep_calls == 3:
            fake_mt5.tick_time_msc += 1000

    monkeypatch.setattr(
        mt5_execution_module.time, "sleep", advance_tick_after_delay
    )
    conn = MT5Connector(history_reference_symbol="XAUUSD.f", clock=clock)
    conn.connect()

    closed = conn.get_closed_positions_by_magic(
        magic=202612,
        from_utc=now - timedelta(hours=1),
    )

    assert closed == []
    assert sleep_calls == 3
    assert fake_mt5.history_query_ranges
    query_start, query_end = fake_mt5.history_query_ranges[0]
    expected_start = now - timedelta(hours=1) + offset
    expected_end = now + offset
    assert abs(query_start.timestamp() - expected_start.timestamp()) < 0.1
    assert abs(query_end.timestamp() - expected_end.timestamp()) < 0.1
    conn.shutdown()


def test_get_closed_positions_by_magic_raises_when_history_query_fails(
    fake_mt5: _FakeMT5Module,
) -> None:
    conn = MT5Connector()
    assert conn.connect() is True
    mt5_session_module.mt5.history_deals_get = lambda *_args: None  # type: ignore[attr-defined]

    with pytest.raises(RuntimeError, match="Không thể lấy lịch sử deal"):
        conn.get_closed_positions_by_magic(
            magic=12345,
            from_utc=datetime(2026, 12, 17, tzinfo=timezone.utc),
        )