from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class MarketDataConfig:
    symbol: str
    price_digits: Optional[int] = None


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
