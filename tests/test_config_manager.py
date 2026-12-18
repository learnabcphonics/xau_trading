from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

import pytest
import yaml

from src.core.config.exceptions import ConfigValidationError
from src.core.config.manager import ConfigManager


def _write_risk_yaml(
    config_dir,
    overrides: dict[str, object] | None = None,
    missing: tuple[str, ...] = (),
) -> None:
    config_dir.mkdir(parents=True, exist_ok=True)
    canonical_config = Path(__file__).resolve().parents[1] / "config" / "risk.yaml"
    values = yaml.safe_load(canonical_config.read_text(encoding="utf-8"))["risk"]
    for key in missing:
        values.pop(key)
    if overrides:
        values.update(overrides)
    (config_dir / "risk.yaml").write_text(
        yaml.safe_dump({"risk": values}, sort_keys=False),
        encoding="utf-8",
    )


def test_config_manager_merges_sources_by_precedence(tmp_path):
    config_dir = tmp_path / "config"
    environments_dir = config_dir / "environments"
    environments_dir.mkdir(parents=True)
    (config_dir / "base.yaml").write_text(
        "market_data:\n  symbol: XAUUSD\nrisk:\n  max_daily_loss_pct: 3\n",
        encoding="utf-8",
    )
    _write_risk_yaml(config_dir, {"max_daily_loss_pct": 2.5})
    (environments_dir / "testing.yaml").write_text(
        "risk:\n  max_daily_loss_pct: 4\n", encoding="utf-8"
    )

    class TestSecrets:
        def load_secrets(self):
            return {"mt5_password": "secret-password"}

    config = ConfigManager(
        config_dir=config_dir,
        environment="testing",
        environ={"SOFT_DAILY_LOSS_PCT": "5"},
        secret_provider=TestSecrets(),
    ).load(cli_overrides={"risk": {"max_daily_loss_pct": 6}})

    assert config.app_settings.symbol == "XAUUSD"
    assert config.app_settings.mt5_password == "secret-password"
    assert config.risk_config.max_daily_loss_pct == 6


def test_default_config_loads_risk_yaml_values():
    config = ConfigManager(environ={}).load()

    assert config.app_settings.symbol == "XAUUSD.f"
    assert config.app_settings.allow_live_trading is False
    assert asdict(config.risk_config) == {
        "risk_per_trade_pct": 0.5,
        "max_daily_loss_pct": 2.0,
        "max_drawdown_pct": 10.0,
        "reduced_risk_pct": 0.25,
        "sl_buffer_mult": 1.15,
        "max_consecutive_losses": 3,
        "max_open_positions": 3,
        "max_positions_per_symbol": 1,
        "max_total_open_risk_pct": 1.5,
        "min_free_margin_buffer_pct": 20.0,
        "max_spread_points": 40,
        "lookback_days": 1,
        "forward_minutes": 5,
        "fallback_lot": 0.01,
        "include_unrealized_in_daily_loss": False,
        "block_when_history_unsynced": False,
    }


def test_config_manager_converts_environment_risk_values():
    config = ConfigManager(
        environ={
            "SYMBOL": "XAUUSD.f",
            "ALLOW_LIVE_TRADING": "false",
            "MAX_CONSECUTIVE_LOSSES": "6",
            "RISK_BLOCK_WHEN_HISTORY_UNSYNCED": "true",
        },
    ).load()

    assert config.app_settings.allow_live_trading is False
    assert config.risk_config.max_consecutive_losses == 6
    assert config.risk_config.block_when_history_unsynced is True


def test_config_manager_rejects_invalid_risk_value():
    with pytest.raises(ConfigValidationError, match=r"risk\.max_open_positions"):
        ConfigManager(environ={"SYMBOL": "XAUUSD.f"}).load(
            cli_overrides={"risk": {"max_open_positions": 0}}
        )


def test_config_manager_rejects_missing_risk_parameter(tmp_path):
    (tmp_path / "market_data.yaml").write_text(
        "market_data:\n  symbol: XAUUSD.f\n", encoding="utf-8"
    )
    _write_risk_yaml(tmp_path, missing=("fallback_lot",))

    with pytest.raises(
        ConfigValidationError,
        match="Thiếu cấu hình Risk bắt buộc: fallback_lot",
    ):
        ConfigManager(config_dir=tmp_path, environ={}).load()


def test_config_manager_rejects_extra_risk_parameter(tmp_path):
    (tmp_path / "market_data.yaml").write_text(
        "market_data:\n  symbol: XAUUSD.f\n", encoding="utf-8"
    )
    _write_risk_yaml(tmp_path, {"unrecognized_limit": 1})

    with pytest.raises(
        ConfigValidationError,
        match="Không nhận diện được cấu hình: risk.unrecognized_limit",
    ):
        ConfigManager(config_dir=tmp_path, environ={}).load()


def test_config_manager_rejects_unknown_yaml_keys(tmp_path):
    (tmp_path / "base.yaml").write_text("unexpected: true\n", encoding="utf-8")

    with pytest.raises(ValueError, match="Không nhận diện được cấu hình"):
        ConfigManager(config_dir=tmp_path, environ={}).load()
