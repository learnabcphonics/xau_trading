from __future__ import annotations

from datetime import datetime
from typing import Optional

from src.core.time import Clock, SystemClock
from src.execution import (
    AccountTradingInfo,
    ClosedPositionSummary,
    OpenPositionInfo,
    OrderExecutionResult,
    PositionCloseResult,
    TradeIntent,
)
from src.market_data import Candle, SymbolInfo, Timeframe

from .base import BaseBrokerConnector
from .mt5_execution import MT5ExecutionAdapter
from .mt5_market_data import MT5MarketDataAdapter
from .mt5_session import MT5Session


class MT5Connector(BaseBrokerConnector):
    def __init__(
        self,
        login: Optional[int] = None,
        password: Optional[str] = None,
        server: Optional[str] = None,
        path: Optional[str] = None,
        allow_live_trading: bool = False,
        history_reference_symbol: Optional[str] = None,
        clock: Optional[Clock] = None,
    ) -> None:
        self.login = login
        self.password = password
        self.server = server
        self.path = path
        self.allow_live_trading = allow_live_trading
        self.history_reference_symbol = history_reference_symbol
        self.clock = clock if clock is not None else SystemClock()

        self._session = MT5Session(
            login=login,
            password=password,
            server=server,
            path=path,
        )
        self._market_data = MT5MarketDataAdapter(self._session, clock=self.clock)
        self._execution = MT5ExecutionAdapter(
            session=self._session,
            market_data=self._market_data,
            login=login,
            server=server,
            allow_live_trading=allow_live_trading,
            history_reference_symbol=history_reference_symbol,
            clock=self.clock,
        )

    def connect(self) -> bool:
        return self._session.connect()

    def shutdown(self) -> None:
        self._session.shutdown()

    def is_connected(self) -> bool:
        return self._session.is_connected()

    def get_account_metrics(self) -> tuple[float, float]:
        return self._execution.get_account_metrics()

    def get_account_trading_info(self) -> AccountTradingInfo:
        return self._execution.get_account_trading_info()

    def get_free_margin(self) -> float:
        return self._execution.get_free_margin()

    def calculate_required_margin(self, intent: TradeIntent, volume: float) -> float:
        return self._execution.calculate_required_margin(intent, volume)

    def get_symbol_info(self, symbol: str) -> SymbolInfo:
        return self._market_data.get_symbol_info(symbol)

    def get_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        from_utc: datetime,
        to_utc: datetime,
    ) -> list[Candle]:
        return self._market_data.get_candles(
            symbol=symbol,
            timeframe=timeframe,
            from_utc=from_utc,
            to_utc=to_utc,
        )

    def get_oldest_candle_time(
        self,
        symbol: str,
        timeframe: Timeframe,
    ) -> Optional[datetime]:
        return self._market_data.get_oldest_candle_time(symbol, timeframe)

    def send_market_order(
        self,
        intent: TradeIntent,
        lot: float,
        magic: int,
        deviation: int = 20,
        comment: str = "xau_trading",
        digits_override: Optional[int] = None,
    ) -> OrderExecutionResult:
        return self._execution.send_market_order(
            intent=intent,
            lot=lot,
            magic=magic,
            deviation=deviation,
            comment=comment,
            digits_override=digits_override,
        )

    def get_open_positions(
        self,
        symbol: Optional[str] = None,
        magic: Optional[int] = None,
    ) -> list[OpenPositionInfo]:
        return self._execution.get_open_positions(symbol=symbol, magic=magic)

    def close_position_by_ticket(
        self,
        ticket: int,
        deviation: int = 20,
        comment: str = "xau_close_ticket",
        digits_override: Optional[int] = None,
    ) -> PositionCloseResult:
        return self._execution.close_position_by_ticket(
            ticket=ticket,
            deviation=deviation,
            comment=comment,
            digits_override=digits_override,
        )

    def close_positions_by_magic(
        self,
        magic: int,
        symbol: Optional[str] = None,
        deviation: int = 20,
        comment: str = "xau_close_magic",
        digits_override: Optional[int] = None,
    ) -> list[PositionCloseResult]:
        return self._execution.close_positions_by_magic(
            magic=magic,
            symbol=symbol,
            deviation=deviation,
            comment=comment,
            digits_override=digits_override,
        )

    def get_closed_positions_by_magic(
        self,
        magic: int,
        from_utc: datetime,
        to_utc: Optional[datetime] = None,
        symbol: Optional[str] = None,
    ) -> list[ClosedPositionSummary]:
        return self._execution.get_closed_positions_by_magic(
            magic=magic,
            from_utc=from_utc,
            to_utc=to_utc,
            symbol=symbol,
        )
