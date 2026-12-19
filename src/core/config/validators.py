from __future__ import annotations

from dataclasses import MISSING, fields
import math
from typing import Any, Mapping, get_args, get_type_hints

from src.execution import ExecutionConfig
from src.market_data import MarketDataConfig, TradingCalendarConfig
from src.risk.models import RiskConfig
from .exceptions import ConfigValidationError
from .settings import AppSettings


def validate_required_fields(
    values: Mapping[str, Any], config_type: type[Any], section: str
) -> None:
    hints = get_type_hints(config_type)
    missing = []
    for field in fields(config_type):
        if field.name in values:
            continue
        if field.default is not MISSING or field.default_factory is not MISSING:
            continue
        if type(None) in get_args(hints[field.name]):
            continue
        missing.append(field.name)

    if not missing:
        return
    if config_type is MarketDataConfig and "symbol" in missing:
        raise ConfigValidationError("SYMBOL phải được cấu hình.")
    if config_type is RiskConfig:
        raise ConfigValidationError(
            "Thiếu cấu hình Risk bắt buộc: " + ", ".join(sorted(missing)) + "."
        )
    if config_type is ExecutionConfig:
        raise ConfigValidationError(
            "Thiếu cấu hình Execution bắt buộc: "
            + ", ".join(sorted(missing))
            + "."
        )
    raise ConfigValidationError(
        f"Thiếu cấu hình bắt buộc trong {section}: " + ", ".join(sorted(missing)) + "."
    )


def validate_app_settings(settings: AppSettings) -> None:
    if settings.mt5_login is not None and settings.mt5_login <= 0:
        raise ConfigValidationError("mt5_login phải lớn hơn 0.")


def validate_execution_config(config: ExecutionConfig) -> None:
    if config.magic_number < 0:
        raise ConfigValidationError("execution.magic_number không được âm.")


def validate_market_data_config(config: MarketDataConfig) -> None:
    if not config.symbol.strip():
        raise ConfigValidationError("market_data.symbol phải được cấu hình.")
    if config.price_digits is not None and config.price_digits < 0:
        raise ConfigValidationError("market_data.price_digits không được âm.")
    if (
        isinstance(config.sync_chunk_bars, bool)
        or not isinstance(config.sync_chunk_bars, int)
        or config.sync_chunk_bars < 1
    ):
        raise ConfigValidationError(
            "market_data.sync_chunk_bars phải là số nguyên lớn hơn 0."
        )
    if config.calendar is not None and not isinstance(
        config.calendar, TradingCalendarConfig
    ):
        raise ConfigValidationError("market_data.calendar không hợp lệ.")


def validate_risk_config(config: RiskConfig) -> None:
    percentages = {
        "risk_per_trade_pct": config.risk_per_trade_pct,
        "max_daily_loss_pct": config.max_daily_loss_pct,
        "max_drawdown_pct": config.max_drawdown_pct,
        "reduced_risk_pct": config.reduced_risk_pct,
        "max_total_open_risk_pct": config.max_total_open_risk_pct,
        "min_free_margin_buffer_pct": config.min_free_margin_buffer_pct,
    }
    for name, value in percentages.items():
        if not math.isfinite(value) or not 0 <= value <= 100:
            raise ConfigValidationError(
                f"risk.{name} phải nằm trong khoảng từ 0 đến 100."
            )

    if not math.isfinite(config.sl_buffer_mult) or config.sl_buffer_mult <= 0:
        raise ConfigValidationError("risk.sl_buffer_mult phải lớn hơn 0.")
    if config.max_consecutive_losses < 0:
        raise ConfigValidationError("risk.max_consecutive_losses không được âm.")
    if config.max_open_positions < 1:
        raise ConfigValidationError("risk.max_open_positions phải lớn hơn 0.")
    if config.max_positions_per_symbol < 1:
        raise ConfigValidationError("risk.max_positions_per_symbol phải lớn hơn 0.")
    if config.max_spread_points < 0:
        raise ConfigValidationError("risk.max_spread_points không được âm.")
    if config.lookback_days < 1:
        raise ConfigValidationError("risk.lookback_days phải lớn hơn 0.")
    if config.forward_minutes < 0:
        raise ConfigValidationError("risk.forward_minutes không được âm.")
    if not math.isfinite(config.fallback_lot) or config.fallback_lot <= 0:
        raise ConfigValidationError("risk.fallback_lot phải lớn hơn 0.")
