from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class AppSettings:
    mt5_login: Optional[int]
    mt5_password: Optional[str]
    mt5_server: Optional[str]
    mt5_path: Optional[str]
    state_file: str = "runtime_state.json"
    risk_state_db: str = "data/state/risk_state.sqlite3"
