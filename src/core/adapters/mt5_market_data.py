from __future__ import annotations

from src.market_data import MarketDataProvider, SymbolInfo
from src.core.errors import AdapterError

from .mt5_session import MT5Session


class MT5MarketDataAdapter(MarketDataProvider):
    def __init__(self, session: MT5Session) -> None:
        self._session = session
        self._mt5 = session.api

    def get_symbol_info(self, symbol: str) -> SymbolInfo:
        if not self._session.is_connected():
            raise AdapterError("MT5 chưa kết nối.")
        if not self._mt5.symbol_select(symbol, True):
            raise AdapterError(f"Không kích hoạt được symbol '{symbol}': {self._mt5.last_error()}")

        info = self._mt5.symbol_info(symbol)
        tick = self._mt5.symbol_info_tick(symbol)
        if info is None or tick is None:
            raise AdapterError(f"Không lấy được symbol_info hoặc tick cho '{symbol}'")

        tick_size = float(info.trade_tick_size)
        tick_value = (
            float(info.trade_tick_value)
            if float(info.trade_tick_value) > 0
            else float(info.trade_contract_size) * tick_size
        )
        digits = int(getattr(info, "digits", 2) or 2)

        return SymbolInfo(
            symbol=symbol,
            digits=digits,
            point=float(info.point),
            tick_size=tick_size,
            tick_value=tick_value,
            volume_min=float(info.volume_min),
            volume_max=float(info.volume_max),
            volume_step=float(info.volume_step),
            spread_points=int(info.spread),
            bid=float(tick.bid),
            ask=float(tick.ask),
        )
