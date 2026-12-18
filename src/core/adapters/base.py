from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import Optional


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


class BaseBrokerConnector(ABC):
    @abstractmethod
    def connect(self) -> bool:
        """Khởi tạo và đăng nhập phiên kết nối tới broker/terminal."""

    @abstractmethod
    def shutdown(self) -> None:
        """Đóng kết nối sạch sẽ."""

    @abstractmethod
    def is_connected(self) -> bool:
        """Kiểm tra trạng thái kết nối hiện tại."""

    @abstractmethod
    def get_account_metrics(self) -> tuple[float, float]:
        """Trả về (balance, equity)."""

    @abstractmethod
    def get_symbol_info(self, symbol: str) -> SymbolInfo:
        """Lấy thông số symbol và giá bid/ask/spread hiện tại."""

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
        """Gửi lệnh thị trường kèm SL/TP."""

    @abstractmethod
    def get_open_positions(
        self,
        symbol: Optional[str] = None,
        magic: Optional[int] = None,
    ) -> list[OpenPositionInfo]:
        """Lấy danh sách vị thế đang mở (lọc theo symbol và/hoặc magic)."""

    @abstractmethod
    def close_position_by_ticket(
        self,
        ticket: int,
        deviation: int = 20,
        comment: str = "xau_close_ticket",
        digits_override: Optional[int] = None,
    ) -> PositionCloseResult:
        """Đóng một vị thế mở theo ticket."""

    @abstractmethod
    def close_positions_by_magic(
        self,
        magic: int,
        symbol: Optional[str] = None,
        deviation: int = 20,
        comment: str = "xau_close_magic",
        digits_override: Optional[int] = None,
    ) -> list[PositionCloseResult]:
        """Đóng các vị thế mở khớp magic (và symbol nếu có)."""