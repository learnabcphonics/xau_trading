from __future__ import annotations

from src.risk.models import RiskConfig


_UNIT_TEST_DEFAULTS = {
    "risk_per_trade_pct": 1.0,
    "max_daily_loss_pct": 3.0,
    "max_drawdown_pct": 0.0,
    "max_consecutive_losses": 3,
    "max_open_positions": 3,
    "max_positions_per_symbol": 1,
    "max_total_open_risk_pct": 4.0,
    "min_free_margin_buffer_pct": 20.0,
    "max_spread_points": 60,
    "lookback_days": 1,
    "forward_minutes": 5,
    "fallback_lot": 0.01,
    "include_unrealized_in_daily_loss": False,
    "block_when_history_unsynced": False,
    "reduced_risk_pct": 0.25,
    "sl_buffer_mult": 1.15,
}


def make_test_risk_config(**overrides: object) -> RiskConfig:
    values = {**_UNIT_TEST_DEFAULTS, **overrides}
    return RiskConfig(**values)
