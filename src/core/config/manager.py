from __future__ import annotations

from collections.abc import Mapping
import os
from pathlib import Path
from typing import Any, Optional, Protocol

import yaml

from .settings import AppSettings


class SecretProvider(Protocol):
    def load_secrets(self) -> Mapping[str, Any]:
        """Return secret values keyed by setting name."""
        ...


_SETTING_NAMES = {
    field_name.upper(): field_name
    for field_name in (
        "mt5_login",
        "mt5_password",
        "mt5_server",
        "mt5_path",
        "symbol",
        "price_digits",
        "max_drawdown_pct",
        "soft_daily_loss_pct",
        "base_risk_pct",
        "reduced_risk_pct",
        "max_open_risk_pct",
        "sl_buffer_mult",
        "max_spread_points",
        "magic_number",
        "state_file",
        "risk_state_db",
        "allow_live_trading",
        "max_consecutive_losses",
        "max_open_positions",
        "risk_lookback_days",
        "risk_forward_minutes",
        "risk_fallback_lot",
        "risk_include_unrealized_in_daily_loss",
        "risk_block_when_history_unsynced",
    )
}
_SETTING_NAMES.update(
    {
        "MT5_LOGIN": "mt5_login",
        "MT5_PASSWORD": "mt5_password",
        "MT5_SERVER": "mt5_server",
        "MT5_PATH": "mt5_path",
        "SYMBOL": "symbol",
        "PRICE_DIGITS": "price_digits",
        "MAX_DRAWDOWN_PCT": "max_drawdown_pct",
        "SOFT_DAILY_LOSS_PCT": "soft_daily_loss_pct",
        "BASE_RISK_PCT": "base_risk_pct",
        "REDUCED_RISK_PCT": "reduced_risk_pct",
        "MAX_OPEN_RISK_PCT": "max_open_risk_pct",
        "SL_BUFFER_MULT": "sl_buffer_mult",
        "MAX_SPREAD_POINTS": "max_spread_points",
        "MAGIC_NUMBER": "magic_number",
        "STATE_FILE": "state_file",
        "RISK_STATE_DB": "risk_state_db",
        "ALLOW_LIVE_TRADING": "allow_live_trading",
        "MAX_CONSECUTIVE_LOSSES": "max_consecutive_losses",
        "MAX_OPEN_POSITIONS": "max_open_positions",
        "RISK_LOOKBACK_DAYS": "risk_lookback_days",
        "RISK_FORWARD_MINUTES": "risk_forward_minutes",
        "RISK_FALLBACK_LOT": "risk_fallback_lot",
        "RISK_INCLUDE_UNREALIZED_IN_DAILY_LOSS": (
            "risk_include_unrealized_in_daily_loss"
        ),
        "RISK_BLOCK_WHEN_HISTORY_UNSYNCED": "risk_block_when_history_unsynced",
    }
)
_SECTION_ALIASES = {
    "mt5.login": "mt5_login",
    "mt5.password": "mt5_password",
    "mt5.server": "mt5_server",
    "mt5.path": "mt5_path",
    "risk.max_drawdown_pct": "max_drawdown_pct",
    "risk.max_daily_loss_pct": "soft_daily_loss_pct",
    "risk.risk_per_trade_pct": "base_risk_pct",
    "risk.reduced_risk_pct": "reduced_risk_pct",
    "risk.max_total_open_risk_pct": "max_open_risk_pct",
    "risk.max_consecutive_losses": "max_consecutive_losses",
    "risk.max_open_positions": "max_open_positions",
    "risk.max_spread_points": "max_spread_points",
    "risk.lookback_days": "risk_lookback_days",
    "risk.forward_minutes": "risk_forward_minutes",
    "risk.fallback_lot": "risk_fallback_lot",
    "risk.include_unrealized_in_daily_loss": (
        "risk_include_unrealized_in_daily_loss"
    ),
    "risk.block_when_history_unsynced": "risk_block_when_history_unsynced",
    "execution.allow_live_trading": "allow_live_trading",
    "execution.magic_number": "magic_number",
    "execution.sl_buffer_mult": "sl_buffer_mult",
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

    def load(self, cli_overrides: Optional[Mapping[str, Any]] = None) -> AppSettings:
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

        return AppSettings.from_mapping(values)

    def _merge_yaml(self, values: dict[str, Any], path: Path) -> None:
        if not path.exists():
            return
        try:
            with path.open("r", encoding="utf-8") as config_file:
                document = yaml.safe_load(config_file)
        except (OSError, yaml.YAMLError) as error:
            raise ValueError(f"Không thể đọc cấu hình YAML {path}: {error}") from error
        if document is None:
            return
        if not isinstance(document, Mapping):
            raise ValueError(f"Cấu hình YAML {path} phải là một object.")
        values.update(_normalize_mapping(document))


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
