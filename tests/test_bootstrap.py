from __future__ import annotations

from unittest.mock import Mock

from src.bootstrap import application
from src.core.config.manager import ApplicationConfig
from src.core.config.settings import AppSettings
from src.execution import ExecutionConfig
from src.market_data import MarketDataConfig
from tests.risk_config_helpers import make_test_risk_config


def test_build_container_composes_dependencies_and_closes_them(monkeypatch):
    settings = AppSettings(
        mt5_login=123,
        mt5_password=None,
        mt5_server="demo",
        mt5_path=None,
    )
    config = ApplicationConfig(
        app_settings=settings,
        risk_config=make_test_risk_config(),
        execution_config=ExecutionConfig(
            allow_live_trading=False,
            magic_number=202612,
        ),
        market_data_config=MarketDataConfig(symbol="XAUUSD.f"),
    )
    config_manager = Mock()
    config_manager.load.return_value = config
    logger = Mock()
    connector = Mock()
    connector.connect.return_value = True
    persistence = Mock()
    guard = Mock()
    connector_factory = Mock(return_value=connector)
    repository_factory = Mock(return_value=persistence)

    monkeypatch.setattr(application, "load_dotenv", Mock())
    monkeypatch.setattr(application, "ConfigManager", Mock(return_value=config_manager))
    monkeypatch.setattr(application, "setup_logger", Mock(return_value=logger))
    monkeypatch.setattr(application, "MT5Connector", connector_factory)
    monkeypatch.setattr(application, "RiskRepository", repository_factory)
    guard_factory = Mock(return_value=guard)
    monkeypatch.setattr(application, "RiskGuard", guard_factory)

    container = application.build_container(log_dir="test-logs")

    assert container is not None
    assert container.application_config is config
    assert container.connector is connector
    assert container.persistence is persistence
    assert container.guard is guard
    assert connector_factory.call_args.kwargs["clock"] is container.clock
    assert connector_factory.call_args.kwargs["allow_live_trading"] is False
    assert connector_factory.call_args.kwargs["history_reference_symbol"] == "XAUUSD.f"
    assert repository_factory.call_args.kwargs["clock"] is container.clock
    persistence.import_legacy_account_state.assert_called_once_with(
        state_path=settings.state_file,
        account_key="demo:123",
        magic=config.execution_config.magic_number,
    )
    guard_factory.assert_called_once()
    assert guard_factory.call_args.kwargs["clock"] is container.clock
    assert guard_factory.call_args.kwargs["magic"] == config.execution_config.magic_number

    container.close()

    connector.shutdown.assert_called_once_with()
    persistence.close.assert_called_once_with()


def test_build_container_does_not_create_persistence_when_connect_fails(monkeypatch):
    config = ApplicationConfig(
        app_settings=AppSettings(
            mt5_login=123,
            mt5_password=None,
            mt5_server="demo",
            mt5_path=None,
        ),
        risk_config=make_test_risk_config(),
        execution_config=ExecutionConfig(
            allow_live_trading=False,
            magic_number=202612,
        ),
        market_data_config=MarketDataConfig(symbol="XAUUSD.f"),
    )
    config_manager = Mock()
    config_manager.load.return_value = config
    connector = Mock()
    connector.connect.return_value = False
    repository_factory = Mock()

    monkeypatch.setattr(application, "load_dotenv", Mock())
    monkeypatch.setattr(application, "ConfigManager", Mock(return_value=config_manager))
    monkeypatch.setattr(application, "setup_logger", Mock(return_value=Mock()))
    monkeypatch.setattr(application, "MT5Connector", Mock(return_value=connector))
    monkeypatch.setattr(application, "RiskRepository", repository_factory)

    assert application.build_container() is None

    repository_factory.assert_not_called()
