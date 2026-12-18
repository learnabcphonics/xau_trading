from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass(frozen=True)
class RiskConfig:
    risk_per_trade_pct: float = 1.0
    max_daily_loss_pct: float = 3.0
    max_drawdown_pct: float = 0.0
    max_consecutive_losses: int = 3
    max_open_positions: int = 3
    max_positions_per_symbol: int = 1
    max_total_open_risk_pct: float = 4.0
    min_free_margin_buffer_pct: float = 20.0
    max_spread_points: int = 60
    lookback_days: int = 1
    forward_minutes: int = 5
    fallback_lot: float = 0.01
    include_unrealized_in_daily_loss: bool = False
    block_when_history_unsynced: bool = False


@dataclass(frozen=True)
class AccountRiskSnapshot:
    evaluated_at_utc: datetime
    day_start_utc: datetime
    balance: float
    equity: float
    free_margin: float
    open_positions_count: int
    symbol_open_positions_count: int
    open_risk_amount: float
    open_risk_pct: float
    realized_pnl: float
    unrealized_pnl: float
    history_synced: bool = True
    closed_positions_count: int = 0
    consecutive_losses: int = 0
    note: Optional[str] = None
    peak_equity: float = 0.0
    day_start_equity: float = 0.0
    unquantified_open_risk_count: int = 0

    @property
    def base_capital(self) -> float:
        """Vốn nền thống nhất: equity hiện tại, fallback về balance."""
        equity = float(self.equity)
        balance = float(self.balance)
        return equity if equity > 0 else (balance if balance > 0 else 0.0)

    @property
    def effective_daily_pnl(self) -> float:
        """Lỗ/lãi ngày hiệu dụng theo cấu hình (mặc định chỉ tính phần âm nếu có)."""
        if self.realized_pnl < 0 or self.unrealized_pnl < 0:
            return round(self.realized_pnl + self.unrealized_pnl, 4)
        return round(self.realized_pnl, 4)


@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    lot: float
    reason: str
    evaluated_at_utc: datetime
    snapshot: Optional[AccountRiskSnapshot] = None
    decision_id: Optional[str] = None