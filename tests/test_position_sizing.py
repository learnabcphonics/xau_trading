from __future__ import annotations

import pytest

from src.core.adapters.base import SymbolInfo
from src.risk.position_sizing import calc_position_size, snap_volume_to_step


def _make_symbol_info(
    *,
    tick_size: float = 0.01,
    tick_value: float = 0.01,
    volume_min: float = 0.01,
    volume_max: float = 10.0,
    volume_step: float = 0.01,
    spread_points: int = 20,
) -> SymbolInfo:
    return SymbolInfo(
        symbol="XAUUSD.f",
        digits=2,
        point=0.01,
        tick_size=tick_size,
        tick_value=tick_value,
        volume_min=volume_min,
        volume_max=volume_max,
        volume_step=volume_step,
        spread_points=spread_points,
        bid=3676.50,
        ask=3676.70,
    )


def test_snap_volume_to_step_floor_and_bounds():
    assert snap_volume_to_step(0.039, 0.01, 10.0, 0.01) == pytest.approx(0.03)
    assert snap_volume_to_step(0.002, 0.01, 10.0, 0.01) == pytest.approx(0.01)
    assert snap_volume_to_step(25.75, 0.01, 10.0, 0.01) == pytest.approx(10.0)


def test_calc_position_size_standard_and_step_snapping():
    spec = _make_symbol_info(
        tick_size=0.01,
        tick_value=0.01,
        volume_min=0.01,
        volume_max=10.0,
        volume_step=0.01,
    )
    lot = calc_position_size(
        equity=1000.0,
        entry_price=3680.00,
        stop_loss=3677.00,
        symbol_info=spec,
        risk_per_trade_pct=1.0,
    )
    assert lot == pytest.approx(3.33)


def test_calc_position_size_clamps_to_min_and_max():
    spec = _make_symbol_info(
        tick_size=0.01,
        tick_value=0.01,
        volume_min=0.02,
        volume_max=1.50,
        volume_step=0.02,
    )
    small_lot = calc_position_size(
        equity=100.0,
        entry_price=3680.00,
        stop_loss=3650.00,
        symbol_info=spec,
        risk_per_trade_pct=0.1,
    )
    assert small_lot == pytest.approx(0.02)

    large_lot = calc_position_size(
        equity=100_000.0,
        entry_price=3680.00,
        stop_loss=3679.00,
        symbol_info=spec,
        risk_per_trade_pct=5.0,
    )
    assert large_lot == pytest.approx(1.50)


def test_calc_position_size_invalid_inputs_fallback():
    spec = _make_symbol_info(volume_min=0.01, volume_max=5.0, volume_step=0.01)

    lot_zero_sl = calc_position_size(
        equity=1000.0,
        entry_price=3680.00,
        stop_loss=3680.00,
        symbol_info=spec,
        risk_per_trade_pct=1.0,
        fallback_lot=0.05,
    )
    assert lot_zero_sl == pytest.approx(0.05)

    lot_zero_equity = calc_position_size(
        equity=0.0,
        entry_price=3680.00,
        stop_loss=3675.00,
        symbol_info=spec,
        risk_per_trade_pct=1.0,
        fallback_lot=0.03,
    )
    assert lot_zero_equity == pytest.approx(0.03)