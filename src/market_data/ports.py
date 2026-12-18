from __future__ import annotations

from abc import ABC, abstractmethod

from .models import SymbolInfo


class MarketDataProvider(ABC):
    @abstractmethod
    def get_symbol_info(self, symbol: str) -> SymbolInfo:
        """Return symbol trading specifications and its current bid/ask."""
