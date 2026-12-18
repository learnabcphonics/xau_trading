from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import isfinite

from src.market_data import Timeframe
from src.strategy import SignalDirection


@dataclass(frozen=True)
class BacktestConfig:
    initial_cash: float
    quantity: float
    point_size: float
    slippage_points: float = 0.0
    commission_per_unit: float = 0.0

    def __post_init__(self) -> None:
        values = {
            "initial_cash": self.initial_cash,
            "quantity": self.quantity,
            "point_size": self.point_size,
            "slippage_points": self.slippage_points,
            "commission_per_unit": self.commission_per_unit,
        }
        for name, value in values.items():
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not isfinite(float(value))
            ):
                raise ValueError(f"{name} must be a finite number.")
        if self.initial_cash <= 0:
            raise ValueError("initial_cash must be greater than zero.")
        if self.quantity <= 0:
            raise ValueError("quantity must be greater than zero.")
        if self.point_size <= 0:
            raise ValueError("point_size must be greater than zero.")
        if self.slippage_points < 0:
            raise ValueError("slippage_points must not be negative.")
        if self.commission_per_unit < 0:
            raise ValueError("commission_per_unit must not be negative.")


@dataclass(frozen=True)
class BacktestTrade:
    direction: SignalDirection
    signal_time_utc: datetime
    entry_time_utc: datetime
    exit_time_utc: datetime
    quantity: float
    entry_price: float
    exit_price: float
    gross_pnl: float
    commission: float
    net_pnl: float


@dataclass(frozen=True)
class EquityPoint:
    time_utc: datetime
    cash_balance: float
    equity: float


@dataclass(frozen=True)
class BacktestResult:
    strategy_name: str
    symbol: str
    timeframe: Timeframe
    initial_cash: float
    final_cash: float
    trades: tuple[BacktestTrade, ...]
    equity_curve: tuple[EquityPoint, ...]

    @property
    def total_return_pct(self) -> float:
        return (self.final_cash - self.initial_cash) / self.initial_cash * 100.0

    @property
    def total_commission(self) -> float:
        return sum(trade.commission for trade in self.trades)

    @property
    def max_drawdown_pct(self) -> float:
        peak = self.initial_cash
        max_drawdown = 0.0
        for point in self.equity_curve:
            peak = max(peak, point.equity)
            if peak > 0:
                drawdown = (peak - point.equity) / peak * 100.0
                max_drawdown = max(max_drawdown, drawdown)
        return max_drawdown
