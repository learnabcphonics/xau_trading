from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Optional

from .models import (
    AccountTradingInfo,
    ClosedPositionSummary,
    OpenPositionInfo,
    OrderExecutionResult,
    PositionCloseResult,
    TradeIntent,
)


class ExecutionProvider(ABC):
    @abstractmethod
    def get_account_trading_info(self) -> AccountTradingInfo:
        """Return broker account identity and trading mode for preflight checks."""

    @abstractmethod
    def send_market_order(
        self,
        intent: TradeIntent,
        lot: float,
        magic: int,
        deviation: int = 20,
        comment: str = "xau_trading",
        digits_override: Optional[int] = None,
    ) -> OrderExecutionResult:
        """Submit a market order with its stop loss and optional take profit."""

    @abstractmethod
    def get_open_positions(
        self,
        symbol: Optional[str] = None,
        magic: Optional[int] = None,
    ) -> list[OpenPositionInfo]:
        """Return open positions filtered by symbol and/or strategy magic."""

    @abstractmethod
    def close_position_by_ticket(
        self,
        ticket: int,
        deviation: int = 20,
        comment: str = "xau_close_ticket",
        digits_override: Optional[int] = None,
    ) -> PositionCloseResult:
        """Close one open position by ticket."""

    @abstractmethod
    def close_positions_by_magic(
        self,
        magic: int,
        symbol: Optional[str] = None,
        deviation: int = 20,
        comment: str = "xau_close_magic",
        digits_override: Optional[int] = None,
    ) -> list[PositionCloseResult]:
        """Close open positions for a strategy, optionally filtered by symbol."""

    @abstractmethod
    def get_closed_positions_by_magic(
        self,
        magic: int,
        from_utc: datetime,
        to_utc: Optional[datetime] = None,
        symbol: Optional[str] = None,
    ) -> list[ClosedPositionSummary]:
        """Return closed position summaries in the requested UTC window."""
