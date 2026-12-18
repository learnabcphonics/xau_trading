from __future__ import annotations

import pytest

from src.core.config.manager import ConfigManager


def test_config_manager_merges_sources_by_precedence(tmp_path):
    config_dir = tmp_path / "config"
    environments_dir = config_dir / "environments"
    environments_dir.mkdir(parents=True)
    (config_dir / "base.yaml").write_text(
        "market_data:\n  symbol: XAUUSD\nrisk:\n  max_daily_loss_pct: 3\n",
        encoding="utf-8",
    )
    (config_dir / "risk.yaml").write_text(
        "risk:\n  max_daily_loss_pct: 2.5\n", encoding="utf-8"
    )
    (environments_dir / "testing.yaml").write_text(
        "risk:\n  max_daily_loss_pct: 4\n", encoding="utf-8"
    )

    class TestSecrets:
        def load_secrets(self):
            return {"mt5_password": "secret-password"}

    settings = ConfigManager(
        config_dir=config_dir,
        environment="testing",
        environ={"SOFT_DAILY_LOSS_PCT": "5"},
        secret_provider=TestSecrets(),
    ).load(cli_overrides={"risk": {"max_daily_loss_pct": 6}})

    assert settings.symbol == "XAUUSD"
    assert settings.mt5_password == "secret-password"
    assert settings.soft_daily_loss_pct == 6


def test_default_config_layout_loads_market_and_risk_files():
    settings = ConfigManager().load()

    assert settings.symbol == "XAUUSD.f"
    assert settings.base_risk_pct == 0.5
    assert settings.allow_live_trading is False


def test_config_manager_converts_environment_values_and_builds_risk_config():
    settings = ConfigManager(
        config_dir="missing-config",
        environ={
            "SYMBOL": "XAUUSD.f",
            "ALLOW_LIVE_TRADING": "false",
            "MAX_CONSECUTIVE_LOSSES": "6",
            "RISK_BLOCK_WHEN_HISTORY_UNSYNCED": "true",
        },
    ).load()

    assert settings.allow_live_trading is False
    assert settings.to_risk_config().max_consecutive_losses == 6
    assert settings.to_risk_config().block_when_history_unsynced is True


def test_config_manager_reports_invalid_configuration():
    with pytest.raises(ValueError, match="max_open_positions"):
        ConfigManager(
            config_dir="missing-config",
            environ={"SYMBOL": "XAUUSD.f"},
        ).load(cli_overrides={"risk": {"max_open_positions": 0}})


def test_config_manager_rejects_unknown_yaml_keys(tmp_path):
    (tmp_path / "base.yaml").write_text("unexpected: true\n", encoding="utf-8")

    with pytest.raises(ValueError, match="Không nhận diện được cấu hình"):
        ConfigManager(config_dir=tmp_path, environ={"SYMBOL": "XAUUSD.f"}).load()
