from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields
import math
import os
from pathlib import Path
from typing import Any, Optional, Protocol, get_type_hints

from src.risk.models import RiskConfig
from .converters import coerce_value
from .loader import ConfigLoader
from .settings import AppSettings


@dataclass(frozen=True)
class ApplicationConfig:
    app_settings: AppSettings
    risk_config: RiskConfig


class SecretProvider(Protocol):
    def load_secrets(self) -> Mapping[str, Any]:
        """Return secret values keyed by setting name."""
        ...


_APP_SETTING_NAMES = {field.name.upper(): field.name for field in fields(AppSettings)}
_RISK_SETTING_NAMES = {field.name.upper(): field.name for field in fields(RiskConfig)}
_SETTING_NAMES = {**_APP_SETTING_NAMES, **_RISK_SETTING_NAMES}
_SETTING_NAMES.update(
    {
        "SOFT_DAILY_LOSS_PCT": "max_daily_loss_pct",
        "BASE_RISK_PCT": "risk_per_trade_pct",
        "MAX_OPEN_RISK_PCT": "max_total_open_risk_pct",
        "RISK_LOOKBACK_DAYS": "lookback_days",
        "RISK_FORWARD_MINUTES": "forward_minutes",
        "RISK_FALLBACK_LOT": "fallback_lot",
        "RISK_INCLUDE_UNREALIZED_IN_DAILY_LOSS": "include_unrealized_in_daily_loss",
        "RISK_BLOCK_WHEN_HISTORY_UNSYNCED": "block_when_history_unsynced",
    }
)
_RISK_FIELD_NAMES = {field.name for field in fields(RiskConfig)}
_APP_FIELD_NAMES = {field.name for field in fields(AppSettings)}
_SECTION_ALIASES = {
    **{f"risk.{name}": name for name in _RISK_FIELD_NAMES},
    "mt5.login": "mt5_login",
    "mt5.password": "mt5_password",
    "mt5.server": "mt5_server",
    "mt5.path": "mt5_path",
    "risk.daily_loss_pct": "max_daily_loss_pct",
    "risk.base_risk_pct": "risk_per_trade_pct",
    "execution.allow_live_trading": "allow_live_trading",
    "execution.magic_number": "magic_number",
    "market_data.symbol": "symbol",
    "market_data.price_digits": "price_digits",
}


class ConfigManager:
    """Load, merge, and validate application settings from supported sources."""

    _DOMAIN_FILES = (
        "market_data.yaml",
        "research.yaml",
        "strategy.yaml",
        "backtesting.yaml",
        "risk.yaml",
        "execution.yaml",
        "monitoring.yaml",
    )

    def __init__(
        self,
        config_dir: str | Path = "config",
        environment: Optional[str] = None,
        environ: Optional[Mapping[str, str]] = None,
        secret_provider: Optional[SecretProvider] = None,
    ) -> None:
        if environ is None:
            self.environ = os.environ
        else:
            self.environ = environ
        self.config_dir = Path(config_dir)
        self.environment = environment or self.environ.get("APP_ENV", "development")
        if not self.environment or Path(self.environment).name != self.environment:
            raise ValueError("APP_ENV phải là tên môi trường hợp lệ.")
        self.secret_provider = secret_provider
        self.loader = ConfigLoader()

    def load(
        self, cli_overrides: Optional[Mapping[str, Any]] = None
    ) -> ApplicationConfig:
        values: dict[str, Any] = {}
        self._merge_yaml(values, self.config_dir / "base.yaml")
        for filename in self._DOMAIN_FILES:
            self._merge_yaml(values, self.config_dir / filename)
        self._merge_yaml(
            values, self.config_dir / "environments" / f"{self.environment}.yaml"
        )

        if self.secret_provider is not None:
            values.update(_normalize_mapping(self.secret_provider.load_secrets()))

        for key, value in self.environ.items():
            if key == "APP_ENV":
                continue
            canonical_key = _canonical_key(key)
            if canonical_key is not None:
                values[canonical_key] = value

        if cli_overrides is not None:
            values.update(_normalize_mapping(cli_overrides))

        app_values = {
            key: value for key, value in values.items() if key in _APP_FIELD_NAMES
        }
        risk_values = {
            key: value for key, value in values.items() if key in _RISK_FIELD_NAMES
        }
        return ApplicationConfig(
            app_settings=AppSettings.from_mapping(app_values),
            risk_config=_build_risk_config(risk_values),
        )

    def _merge_yaml(self, values: dict[str, Any], path: Path) -> None:
        document = self.loader.load_yaml(path)
        values.update(_normalize_mapping(document))


def _build_risk_config(values: Mapping[str, Any]) -> RiskConfig:
    missing = sorted(_RISK_FIELD_NAMES - values.keys())
    if missing:
        raise ValueError(
            "Thiếu cấu hình Risk bắt buộc: " + ", ".join(missing) + "."
        )

    hints = get_type_hints(RiskConfig)
    parsed = {
        field.name: coerce_value(
            f"risk.{field.name}", values[field.name], hints[field.name]
        )
        for field in fields(RiskConfig)
    }
    config = RiskConfig(**parsed)
    _validate_risk_config(config)
    return config


def _validate_risk_config(config: RiskConfig) -> None:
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
            raise ValueError(f"risk.{name} phải nằm trong khoảng từ 0 đến 100.")

    if not math.isfinite(config.sl_buffer_mult) or config.sl_buffer_mult <= 0:
        raise ValueError("risk.sl_buffer_mult phải lớn hơn 0.")
    if config.max_consecutive_losses < 0:
        raise ValueError("risk.max_consecutive_losses không được âm.")
    if config.max_open_positions < 1:
        raise ValueError("risk.max_open_positions phải lớn hơn 0.")
    if config.max_positions_per_symbol < 1:
        raise ValueError("risk.max_positions_per_symbol phải lớn hơn 0.")
    if config.max_spread_points < 0:
        raise ValueError("risk.max_spread_points không được âm.")
    if config.lookback_days < 1:
        raise ValueError("risk.lookback_days phải lớn hơn 0.")
    if config.forward_minutes < 0:
        raise ValueError("risk.forward_minutes không được âm.")
    if not math.isfinite(config.fallback_lot) or config.fallback_lot <= 0:
        raise ValueError("risk.fallback_lot phải lớn hơn 0.")


def _canonical_key(key: str) -> Optional[str]:
    normalized = key.strip().lower()
    if normalized in _SECTION_ALIASES:
        return _SECTION_ALIASES[normalized]
    normalized = normalized.replace(".", "_")
    return _SETTING_NAMES.get(normalized.upper())


def _normalize_mapping(source: Mapping[str, Any]) -> dict[str, Any]:
    flattened: dict[str, Any] = {}

    def visit(mapping: Mapping[str, Any], prefix: str = "") -> None:
        for key, value in mapping.items():
            if not isinstance(key, str):
                raise ValueError("Tên cấu hình phải là chuỗi.")
            path = f"{prefix}.{key.strip().lower()}" if prefix else key.strip().lower()
            if isinstance(value, Mapping):
                visit(value, path)
                continue
            canonical_key = _canonical_key(path)
            if canonical_key is None:
                raise ValueError(f"Không nhận diện được cấu hình: {path}.")
            flattened[canonical_key] = value

    visit(source)
    return flattened
