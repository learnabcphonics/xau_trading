from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields
import os
from pathlib import Path
from typing import Any, Optional, Protocol

from src.execution import ExecutionConfig
from src.market_data import MarketDataConfig
from src.risk.models import RiskConfig
from .converters import convert_mapping
from .exceptions import ConfigValidationError
from .loader import ConfigLoader
from .market_data_calendar import parse_market_data_calendar
from .settings import AppSettings
from .validators import (
    validate_app_settings,
    validate_execution_config,
    validate_market_data_config,
    validate_required_fields,
    validate_risk_config,
)


@dataclass(frozen=True)
class ApplicationConfig:
    app_settings: AppSettings
    risk_config: RiskConfig
    execution_config: ExecutionConfig
    market_data_config: MarketDataConfig


class SecretProvider(Protocol):
    def load_secrets(self) -> Mapping[str, Any]:
        """Return secret values keyed by setting name."""
        ...


_APP_SETTING_NAMES = {field.name.upper(): field.name for field in fields(AppSettings)}
_RISK_SETTING_NAMES = {field.name.upper(): field.name for field in fields(RiskConfig)}
_EXECUTION_SETTING_NAMES = {
    field.name.upper(): field.name for field in fields(ExecutionConfig)
}
_MARKET_DATA_SETTING_NAMES = {
    field.name.upper(): field.name for field in fields(MarketDataConfig)
}
_SETTING_NAMES = {
    **_APP_SETTING_NAMES,
    **_RISK_SETTING_NAMES,
    **_EXECUTION_SETTING_NAMES,
    **_MARKET_DATA_SETTING_NAMES,
}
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
_EXECUTION_FIELD_NAMES = {field.name for field in fields(ExecutionConfig)}
_MARKET_DATA_FIELD_NAMES = {field.name for field in fields(MarketDataConfig)}
_DOMAIN_FIELD_NAMES = (
    _RISK_FIELD_NAMES | _EXECUTION_FIELD_NAMES | _MARKET_DATA_FIELD_NAMES
)
_SECTION_ALIASES = {
    **{f"risk.{name}": name for name in _RISK_FIELD_NAMES},
    **{f"execution.{name}": name for name in _EXECUTION_FIELD_NAMES},
    **{f"market_data.{name}": name for name in _MARKET_DATA_FIELD_NAMES},
    "mt5.login": "mt5_login",
    "mt5.password": "mt5_password",
    "mt5.server": "mt5_server",
    "mt5.path": "mt5_path",
    "risk.daily_loss_pct": "max_daily_loss_pct",
    "risk.base_risk_pct": "risk_per_trade_pct",
}


class ConfigManager:
    """Coordinate configuration sources and construct typed settings."""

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
            raise ConfigValidationError("APP_ENV phải là tên môi trường hợp lệ.")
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
            secret_values = _normalize_mapping(self.secret_provider.load_secrets())
            _reject_domain_overrides(secret_values, "SecretProvider")
            values.update(secret_values)

        environment_values: dict[str, Any] = {}
        for key, value in self.environ.items():
            if key == "APP_ENV":
                continue
            canonical_key = _canonical_key(key)
            if canonical_key is not None:
                environment_values[canonical_key] = value
        _reject_domain_overrides(environment_values, "Biến môi trường")
        values.update(environment_values)

        if cli_overrides is not None:
            cli_values = _normalize_mapping(cli_overrides)
            _reject_domain_overrides(cli_values, "CLI overrides")
            values.update(cli_values)

        app_values = {
            key: value for key, value in values.items() if key in _APP_FIELD_NAMES
        }
        risk_values = {
            key: value for key, value in values.items() if key in _RISK_FIELD_NAMES
        }
        execution_values = {
            key: value
            for key, value in values.items()
            if key in _EXECUTION_FIELD_NAMES
        }
        market_data_values = {
            key: value
            for key, value in values.items()
            if key in _MARKET_DATA_FIELD_NAMES
        }
        if "calendar" in market_data_values:
            market_data_values["calendar"] = parse_market_data_calendar(
                market_data_values["calendar"]
            )
        validate_required_fields(app_values, AppSettings, "application")
        validate_required_fields(
            market_data_values, MarketDataConfig, "market_data"
        )
        validate_required_fields(risk_values, RiskConfig, "Risk")
        validate_required_fields(
            execution_values, ExecutionConfig, "Execution"
        )
        app_settings = AppSettings(**convert_mapping(app_values, AppSettings, "app"))
        risk_config = RiskConfig(**convert_mapping(risk_values, RiskConfig, "risk"))
        execution_config = ExecutionConfig(
            **convert_mapping(execution_values, ExecutionConfig, "execution")
        )
        market_data_config = MarketDataConfig(
            **convert_mapping(market_data_values, MarketDataConfig, "market_data")
        )
        validate_app_settings(app_settings)
        validate_risk_config(risk_config)
        validate_execution_config(execution_config)
        validate_market_data_config(market_data_config)
        return ApplicationConfig(
            app_settings=app_settings,
            risk_config=risk_config,
            execution_config=execution_config,
            market_data_config=market_data_config,
        )

    def _merge_yaml(self, values: dict[str, Any], path: Path) -> None:
        document = self.loader.load_yaml(path)
        values.update(_normalize_mapping(document))


def _reject_domain_overrides(values: Mapping[str, Any], source: str) -> None:
    domain_keys = sorted(_DOMAIN_FIELD_NAMES.intersection(values))
    if domain_keys:
        raise ConfigValidationError(
            f"{source} không được ghi đè cấu hình domain "
            f"({', '.join(domain_keys)}); hãy khai báo trong YAML."
        )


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
                raise ConfigValidationError("Tên cấu hình phải là chuỗi.")
            path = f"{prefix}.{key.strip().lower()}" if prefix else key.strip().lower()
            canonical_key = _canonical_key(path)
            if canonical_key is not None:
                flattened[canonical_key] = value
                continue
            if isinstance(value, Mapping):
                visit(value, path)
                continue
            raise ConfigValidationError(f"Không nhận diện được cấu hình: {path}.")

    visit(source)
    return flattened
