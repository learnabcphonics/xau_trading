from __future__ import annotations

from abc import abstractmethod

from src.execution import ExecutionProvider
from src.market_data import MarketDataProvider


class BaseBrokerConnector(MarketDataProvider, ExecutionProvider):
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
