from __future__ import annotations

from dataclasses import asdict
from datetime import date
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
    canonical_config = Path(__file__).resolve().parents[2] / "config" / "risk.yaml"
    values = yaml.safe_load(canonical_config.read_text(encoding="utf-8"))["risk"]
    for key in missing:
        values.pop(key)
    if overrides:
        values.update(overrides)
    (config_dir / "risk.yaml").write_text(
        yaml.safe_dump({"risk": values}, sort_keys=False),
        encoding="utf-8",
    )


def _write_execution_yaml(
    config_dir,
    overrides: dict[str, object] | None = None,
    missing: tuple[str, ...] = (),
) -> None:
    config_dir.mkdir(parents=True, exist_ok=True)
    canonical_config = Path(__file__).resolve().parents[2] / "config" / "execution.yaml"
    values = yaml.safe_load(canonical_config.read_text(encoding="utf-8"))["execution"]
    for key in missing:
        values.pop(key)
    if overrides:
        values.update(overrides)
    (config_dir / "execution.yaml").write_text(
        yaml.safe_dump({"execution": values}, sort_keys=False),
        encoding="utf-8",
    )


def _write_market_data_yaml(
    config_dir,
    overrides: dict[str, object] | None = None,
) -> None:
    config_dir.mkdir(parents=True, exist_ok=True)
    canonical_config = (
        Path(__file__).resolve().parents[2] / "config" / "market_data.yaml"
    )
    values = yaml.safe_load(canonical_config.read_text(encoding="utf-8"))[
        "market_data"
    ]
    if overrides:
        values.update(overrides)
    (config_dir / "market_data.yaml").write_text(
        yaml.safe_dump({"market_data": values}, sort_keys=False),
        encoding="utf-8",
    )


def test_config_manager_merges_sources_by_precedence(tmp_path):
    config_dir = tmp_path / "config"
    environments_dir = config_dir / "environments"
    environments_dir.mkdir(parents=True)
    (config_dir / "base.yaml").write_text(
        "mt5:\n  server: base-demo\n"
        "market_data:\n  symbol: XAUUSD\n"
        "risk:\n  max_daily_loss_pct: 3\n",
        encoding="utf-8",
    )
    _write_risk_yaml(config_dir, {"max_daily_loss_pct": 2.5})
    _write_execution_yaml(config_dir)
    (environments_dir / "testing.yaml").write_text(
        "risk:\n  max_daily_loss_pct: 4\n", encoding="utf-8"
    )

    class TestSecrets:
        def load_secrets(self):
            return {"mt5_password": "secret-password"}

    config = ConfigManager(
        config_dir=config_dir,
        environment="testing",
        environ={"MT5_SERVER": "env-demo"},
        secret_provider=TestSecrets(),
    ).load(cli_overrides={"mt5": {"server": "cli-demo"}})

    assert config.market_data_config.symbol == "XAUUSD"
    assert config.app_settings.mt5_password == "secret-password"
    assert config.app_settings.mt5_server == "cli-demo"
    assert config.risk_config.max_daily_loss_pct == 4


def test_default_config_loads_domain_yaml_values():
    config = ConfigManager(environ={}).load()

    assert config.market_data_config.symbol == "XAUUSD.f"
    assert config.market_data_config.price_digits is None
    assert config.market_data_config.sync_chunk_bars == 3000
    assert config.market_data_config.calendar is None
    assert config.execution_config.allow_live_trading is False
    assert config.execution_config.magic_number == 202612
    assert config.app_settings.risk_state_db == "data/state/risk_state.sqlite3"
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


def test_config_manager_parses_market_data_calendar_from_yaml(tmp_path):
    _write_market_data_yaml(
        tmp_path,
        {
            "calendar": {
                "timezone": "UTC",
                "weekly_sessions": [
                    {"weekday": "monday", "open": "09:00", "close": "17:00"}
                ],
                "holidays": ["2026-12-25"],
                "date_overrides": [
                    {
                        "date": "2026-12-24",
                        "sessions": [
                            {"open": "09:00", "close": "13:00"}
                        ],
                    }
                ],
            }
        },
    )
    _write_risk_yaml(tmp_path)
    _write_execution_yaml(tmp_path)

    calendar = (
        ConfigManager(config_dir=tmp_path, environ={})
        .load()
        .market_data_config.calendar
    )

    assert calendar is not None
    assert calendar.timezone == "UTC"
    assert calendar.weekly_sessions[0].weekday == 0
    assert calendar.holidays == {date(2026, 12, 25)}
    assert calendar.date_overrides[0].day == date(2026, 12, 24)
    assert calendar.date_overrides[0].sessions[0].close_time.isoformat() == "13:00:00"


def test_config_manager_rejects_unknown_market_data_calendar_fields(tmp_path):
    _write_market_data_yaml(
        tmp_path,
        {
            "calendar": {
                "timezone": "UTC",
                "weekly_sessions": [
                    {"weekday": "monday", "open": "09:00", "close": "17:00"}
                ],
                "unexpected": True,
            }
        },
    )
    _write_risk_yaml(tmp_path)
    _write_execution_yaml(tmp_path)

    with pytest.raises(ConfigValidationError, match="calendar không nhận diện được"):
        ConfigManager(config_dir=tmp_path, environ={}).load()


def test_config_manager_converts_application_environment_values():
    config = ConfigManager(
        environ={
            "MT5_LOGIN": "12345",
            "MT5_SERVER": "demo-server",
        },
    ).load()

    assert config.app_settings.mt5_login == 12345
    assert config.app_settings.mt5_server == "demo-server"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SYMBOL", "EURUSD"),
        ("PRICE_DIGITS", "3"),
        ("ALLOW_LIVE_TRADING", "true"),
        ("MAGIC_NUMBER", "12345"),
        ("MAX_CONSECUTIVE_LOSSES", "6"),
        ("RISK_BLOCK_WHEN_HISTORY_UNSYNCED", "true"),
    ],
)
def test_config_manager_rejects_domain_environment_overrides(name, value):
    with pytest.raises(ConfigValidationError, match="khai báo trong YAML"):
        ConfigManager(environ={name: value}).load()


def test_config_manager_rejects_domain_secret_provider_values():
    class DomainSecretProvider:
        def load_secrets(self):
            return {"symbol": "EURUSD"}

    with pytest.raises(ConfigValidationError, match="khai báo trong YAML"):
        ConfigManager(
            environ={},
            secret_provider=DomainSecretProvider(),
        ).load()


def test_config_manager_rejects_domain_cli_overrides():
    with pytest.raises(ConfigValidationError, match="khai báo trong YAML"):
        ConfigManager(environ={}).load(
            cli_overrides={"market_data": {"symbol": "EURUSD"}}
        )


def test_config_manager_rejects_invalid_risk_value(tmp_path):
    _write_market_data_yaml(tmp_path)
    _write_risk_yaml(tmp_path, {"max_open_positions": 0})
    _write_execution_yaml(tmp_path)

    with pytest.raises(ConfigValidationError, match=r"risk\.max_open_positions"):
        ConfigManager(config_dir=tmp_path, environ={}).load()


def test_config_manager_rejects_missing_risk_parameter(tmp_path):
    (tmp_path / "market_data.yaml").write_text(
        "market_data:\n  symbol: XAUUSD.f\n", encoding="utf-8"
    )
    _write_risk_yaml(tmp_path, missing=("fallback_lot",))
    _write_execution_yaml(tmp_path)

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
    _write_execution_yaml(tmp_path)

    with pytest.raises(
        ConfigValidationError,
        match="Không nhận diện được cấu hình: risk.unrecognized_limit",
    ):
        ConfigManager(config_dir=tmp_path, environ={}).load()


def test_config_manager_rejects_missing_execution_parameter(tmp_path):
    (tmp_path / "market_data.yaml").write_text(
        "market_data:\n  symbol: XAUUSD.f\n", encoding="utf-8"
    )
    _write_risk_yaml(tmp_path)
    _write_execution_yaml(tmp_path, missing=("magic_number",))

    with pytest.raises(
        ConfigValidationError,
        match="Thiếu cấu hình Execution bắt buộc: magic_number",
    ):
        ConfigManager(config_dir=tmp_path, environ={}).load()


@pytest.mark.parametrize(
    ("section", "values", "message"),
    [
        ("execution", {"magic_number": -1}, "execution.magic_number"),
        ("market_data", {"price_digits": -1}, "market_data.price_digits"),
        (
            "market_data",
            {"sync_chunk_bars": 0},
            "market_data.sync_chunk_bars",
        ),
    ],
)
def test_config_manager_validates_execution_and_market_data_values(
    tmp_path,
    section: str,
    values: dict[str, object],
    message: str,
):
    _write_market_data_yaml(
        tmp_path, values if section == "market_data" else None
    )
    _write_risk_yaml(tmp_path)
    _write_execution_yaml(
        tmp_path, values if section == "execution" else None
    )

    with pytest.raises(ConfigValidationError, match=message):
        ConfigManager(config_dir=tmp_path, environ={}).load()


def test_config_manager_rejects_unknown_yaml_keys(tmp_path):
    (tmp_path / "base.yaml").write_text("unexpected: true\n", encoding="utf-8")

    with pytest.raises(ValueError, match="Không nhận diện được cấu hình"):
        ConfigManager(config_dir=tmp_path, environ={}).load()
