from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional


@dataclass(frozen=True)
class ExecutionConfig:
    allow_live_trading: bool
    magic_number: int


class OrderSide(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class AccountTradeMode(str, Enum):
    DEMO = "demo"
    CONTEST = "contest"
    REAL = "real"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class AccountTradingInfo:
    login: int
    server: str
    trade_mode: AccountTradeMode


@dataclass(frozen=True)
class TradeIntent:
    symbol: str
    side: OrderSide
    entry_price: float
    stop_loss: float
    take_profit: Optional[float] = None
    strategy_name: str = "mvp_intent"


@dataclass(frozen=True)
class OrderExecutionResult:
    success: bool
    ticket: Optional[int]
    fill_price: Optional[float]
    retcode: int
    message: str


@dataclass(frozen=True)
class OpenPositionInfo:
    ticket: int
    position_id: int
    symbol: str
    side: OrderSide
    volume: float
    price_open: float
    sl: float
    tp: float
    magic: int
    comment: str


@dataclass(frozen=True)
class PositionCloseResult:
    ticket: int
    symbol: str
    success: bool
    close_price: Optional[float]
    retcode: int
    message: str


@dataclass(frozen=True)
class ClosedPositionSummary:
    position_id: int
    symbol: str
    magic: int
    net_pnl: float
    close_time_msc: int
