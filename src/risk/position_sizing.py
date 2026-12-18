from __future__ import annotations

from math import floor, isfinite
from typing import Optional

from src.execution import OrderSide
from src.market_data import SymbolInfo


def snap_volume_to_step(
    raw_volume: float,
    volume_min: float,
    volume_max: float,
    volume_step: float,
    fallback_lot: float = 0.01,
) -> float:
    """Làm tròn khối lượng theo bước lot và kẹp vào [volume_min, volume_max]."""
    step = float(volume_step) if float(volume_step) > 0 else 0.01
    min_vol = float(volume_min) if float(volume_min) > 0 else fallback_lot
    max_vol = float(volume_max) if float(volume_max) > 0 else min_vol

    if raw_volume <= 0 or not isfinite(raw_volume):
        return round(max(min_vol, min(max_vol, float(fallback_lot))), 8)

    steps = floor(float(raw_volume) / step)
    snapped = round(steps * step, 8)

    if snapped < min_vol:
        return round(min_vol, 8)
    if snapped > max_vol:
        return round(max_vol, 8)
    return snapped


def is_valid_stop_loss(
    entry_price: float,
    stop_loss: float,
    side: Optional[OrderSide] = None,
) -> bool:
    """Kiểm tra entry_price và stop_loss hữu hạn, dương, khác nhau và đúng phía với chiều lệnh."""
    entry = float(entry_price)
    sl = float(stop_loss)
    if not (isfinite(entry) and isfinite(sl)):
        return False
    if entry <= 0 or sl <= 0:
        return False
    if abs(entry - sl) <= 0:
        return False

    if side == OrderSide.BUY:
        return sl < entry
    if side == OrderSide.SELL:
        return sl > entry
    return True


def calc_position_size_strict(
    equity: float,
    entry_price: float,
    stop_loss: float,
    symbol_info: SymbolInfo,
    risk_per_trade_pct: float,
    side: Optional[OrderSide] = None,
) -> Optional[float]:
    """Tính lot theo % rủi ro; trả về None nếu equity, risk% hoặc stop_loss không hợp lệ."""
    eq = float(equity)
    risk_pct = float(risk_per_trade_pct)
    tick_size = float(symbol_info.tick_size)
    tick_value = float(symbol_info.tick_value)

    if not (isfinite(eq) and isfinite(risk_pct)) or eq <= 0 or risk_pct <= 0:
        return None
    if not is_valid_stop_loss(entry_price=entry_price, stop_loss=stop_loss, side=side):
        return None
    if not (isfinite(tick_size) and isfinite(tick_value)) or tick_size <= 0 or tick_value <= 0:
        return None

    price_distance = abs(float(entry_price) - float(stop_loss))
    ticks = price_distance / tick_size
    loss_per_lot = ticks * tick_value
    if not isfinite(loss_per_lot) or loss_per_lot <= 0:
        return None

    risk_amount = eq * (risk_pct / 100.0)
    raw_lot = risk_amount / loss_per_lot
    if not isfinite(raw_lot) or raw_lot <= 0:
        return None

    return snap_volume_to_step(
        raw_volume=raw_lot,
        volume_min=symbol_info.volume_min,
        volume_max=symbol_info.volume_max,
        volume_step=symbol_info.volume_step,
        fallback_lot=symbol_info.volume_min,
    )


def calc_position_size(
    equity: float,
    entry_price: float,
    stop_loss: float,
    symbol_info: SymbolInfo,
    risk_per_trade_pct: float,
    fallback_lot: float = 0.01,
    side: Optional[OrderSide] = None,
) -> float:
    """Tính lot theo % rủi ro trên equity và khoảng cách SL; dùng fallback_lot nếu dữ liệu không hợp lệ."""
    strict_lot = calc_position_size_strict(
        equity=equity,
        entry_price=entry_price,
        stop_loss=stop_loss,
        symbol_info=symbol_info,
        risk_per_trade_pct=risk_per_trade_pct,
        side=side,
    )
    if strict_lot is not None:
        return strict_lot

    return snap_volume_to_step(
        raw_volume=fallback_lot,
        volume_min=symbol_info.volume_min,
        volume_max=symbol_info.volume_max,
        volume_step=symbol_info.volume_step,
        fallback_lot=fallback_lot,
    )