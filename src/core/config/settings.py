from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class AppSettings:
    mt5_login: Optional[int]
    mt5_password: Optional[str]
    mt5_server: Optional[str]
    mt5_path: Optional[str]
    symbol: str

    price_digits: Optional[int] = None
    magic_number: int = 202612
    state_file: str = "runtime_state.json"
    risk_state_db: str = "risk_state.sqlite3"
    allow_live_trading: bool = False
