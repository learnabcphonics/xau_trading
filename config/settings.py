from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Optional
from dotenv import load_dotenv

from risk.models import RiskConfig

load_dotenv()


def _get_optional_int(name: str) -> Optional[int]:
    val = os.getenv(name, "").strip()
    return int(val) if val else None


def _get_optional_str(name: str) -> Optional[str]:
    val = os.getenv(name, "").strip()
    return val if val else None


def _get_required_str(name: str) -> str:
    val = os.getenv(name, "").strip()
    if not val:
        raise ValueError(f"{name} phải được cấu hình trong .env.")
    return val


def _get_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class AppSettings:
    # MT5 connection
    mt5_login: Optional[int]
    mt5_password: Optional[str]
    mt5_server: Optional[str]
    mt5_path: Optional[str]
    symbol: str

    # Prop & XAUUSD risk rules
    price_digits: Optional[int] = None
    max_drawdown_pct: float = 10.0
    soft_daily_loss_pct: float = 2.0
    base_risk_pct: float = 0.5
    reduced_risk_pct: float = 0.25
    max_open_risk_pct: float = 1.5
    sl_buffer_mult: float = 1.15
    max_spread_points: int = 40
    magic_number: int = 202612
    state_file: str = "runtime_state.json"
    risk_state_db: str = "risk_state.sqlite3"
    allow_live_trading: bool = False

    @classmethod
    def from_env(cls) -> "AppSettings":
        return cls(
            mt5_login=_get_optional_int("MT5_LOGIN"),
            mt5_password=_get_optional_str("MT5_PASSWORD"),
            mt5_server=_get_optional_str("MT5_SERVER"),
            mt5_path=_get_optional_str("MT5_PATH"),
            allow_live_trading=_get_bool("ALLOW_LIVE_TRADING", False),
            symbol=_get_required_str("SYMBOL"),
            price_digits=_get_optional_int("PRICE_DIGITS"),
            max_drawdown_pct=float(os.getenv("MAX_DRAWDOWN_PCT", "10.0")),
            soft_daily_loss_pct=float(os.getenv("SOFT_DAILY_LOSS_PCT", "2.0")),
            base_risk_pct=float(os.getenv("BASE_RISK_PCT", "0.5")),
            reduced_risk_pct=float(os.getenv("REDUCED_RISK_PCT", "0.25")),
            max_open_risk_pct=float(os.getenv("MAX_OPEN_RISK_PCT", "1.5")),
            sl_buffer_mult=float(os.getenv("SL_BUFFER_MULT", "1.15")),
            max_spread_points=int(os.getenv("MAX_SPREAD_POINTS", "40")),
            magic_number=int(os.getenv("MAGIC_NUMBER", "202612")),
            state_file=os.getenv("STATE_FILE", "runtime_state.json").strip()
            or "runtime_state.json",
            risk_state_db=os.getenv("RISK_STATE_DB", "risk_state.sqlite3").strip()
            or "risk_state.sqlite3",
        )

    def to_risk_config(self) -> RiskConfig:
        return RiskConfig(
            risk_per_trade_pct=self.base_risk_pct,
            max_daily_loss_pct=self.soft_daily_loss_pct,
            max_drawdown_pct=self.max_drawdown_pct,
            max_consecutive_losses=int(os.getenv("MAX_CONSECUTIVE_LOSSES", "3")),
            max_open_positions=int(os.getenv("MAX_OPEN_POSITIONS", "3")),
            max_total_open_risk_pct=self.max_open_risk_pct,
            max_spread_points=self.max_spread_points,
            lookback_days=int(os.getenv("RISK_LOOKBACK_DAYS", "1")),
            forward_minutes=int(os.getenv("RISK_FORWARD_MINUTES", "5")),
            fallback_lot=float(os.getenv("RISK_FALLBACK_LOT", "0.01")),
            include_unrealized_in_daily_loss=_get_bool(
                "RISK_INCLUDE_UNREALIZED_IN_DAILY_LOSS", False
            ),
            block_when_history_unsynced=_get_bool(
                "RISK_BLOCK_WHEN_HISTORY_UNSYNCED", False
            ),
        )