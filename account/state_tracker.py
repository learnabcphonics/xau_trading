from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Optional

from src.core.time import Clock, SystemClock, utc_date_key


@dataclass
class AccountState:
    utc_date: str
    day_start_equity: float
    peak_equity: float
    consecutive_losses: int = 0
    open_risk_pct: float = 0.0


class AccountStateTracker:
    def __init__(
        self,
        state_path: str,
        initial_equity: float,
        clock: Optional[Clock] = None,
    ) -> None:
        self.path = Path(state_path)
        self.clock = clock if clock is not None else SystemClock()
        today_utc = self._current_utc_date()
        self.state = self._load_or_init(today_utc, initial_equity)

    def _current_utc_date(self) -> str:
        return utc_date_key(self.clock.now_utc())

    def _load_or_init(self, today_utc: str, equity: float) -> AccountState:
        if self.path.exists():
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            loaded = AccountState(
                utc_date=str(raw.get("utc_date", today_utc)),
                day_start_equity=float(raw.get("day_start_equity", equity)),
                peak_equity=float(raw.get("peak_equity", equity)),
                consecutive_losses=int(raw.get("consecutive_losses", 0)),
                open_risk_pct=float(raw.get("open_risk_pct", 0.0)),
            )
            return self.sync_equity(equity, current_state=loaded)

        state = AccountState(
            utc_date=today_utc,
            day_start_equity=float(equity),
            peak_equity=float(equity),
            consecutive_losses=0,
            open_risk_pct=0.0,
        )
        self.save(state)
        return state

    def sync_equity(
        self,
        current_equity: float,
        current_state: Optional[AccountState] = None,
    ) -> AccountState:
        st = current_state if current_state is not None else self.state
        today_utc = self._current_utc_date()
        equity = float(current_equity)

        if today_utc != st.utc_date:
            st.utc_date = today_utc
            st.day_start_equity = equity

        if equity > st.peak_equity:
            st.peak_equity = equity

        self.state = st
        self.save(st)
        return st

    def record_trade_outcome(self, is_win: bool) -> AccountState:
        if is_win:
            self.state.consecutive_losses = 0
        else:
            self.state.consecutive_losses += 1
        self.save(self.state)
        return self.state

    def set_open_risk_pct(self, open_risk_pct: float) -> AccountState:
        self.state.open_risk_pct = max(0.0, float(open_risk_pct))
        self.save(self.state)
        return self.state

    def save(self, state: Optional[AccountState] = None) -> None:
        target = state if state is not None else self.state
        if target.utc_date:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(target.__dict__, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )