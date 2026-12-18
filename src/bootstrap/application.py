from __future__ import annotations

from typing import Optional

from dotenv import load_dotenv

from src.core.adapters.mt5_connector import MT5Connector
from src.core.config.manager import ConfigManager
from src.core.container import ApplicationContainer
from src.core.logging import setup_logger
from src.core.time import SystemClock
from src.risk.guard import RiskGuard
from src.risk.repositories import RiskRepository


def build_container(log_dir: str = "logs") -> Optional[ApplicationContainer]:
    load_dotenv()
    logger = setup_logger(log_dir)
    application_config = ConfigManager().load()
    settings = application_config.app_settings
    execution_config = application_config.execution_config
    market_data_config = application_config.market_data_config
    clock = SystemClock()

    connector = MT5Connector(
        login=settings.mt5_login,
        password=settings.mt5_password,
        server=settings.mt5_server,
        path=settings.mt5_path,
        allow_live_trading=execution_config.allow_live_trading,
        history_reference_symbol=market_data_config.symbol,
        clock=clock,
    )
    if not connector.connect():
        logger.error("Không thể kết nối tới MetaTrader 5.")
        return None

    persistence: Optional[RiskRepository] = None
    try:
        persistence = RiskRepository(settings.risk_state_db, clock=clock)
        account_key = (
            f"{settings.mt5_server or 'unknown'}:{settings.mt5_login or 'unknown'}"
        )
        persistence.import_legacy_account_state(
            state_path=settings.state_file,
            account_key=account_key,
            magic=execution_config.magic_number,
        )
        guard = RiskGuard(
            config=application_config.risk_config,
            persistence=persistence,
            account_key=account_key,
            magic=execution_config.magic_number,
            margin_calculator=connector.calculate_required_margin,
            clock=clock,
        )
    except BaseException:
        try:
            connector.shutdown()
        finally:
            if persistence is not None:
                persistence.close()
        raise

    return ApplicationContainer(
        application_config=application_config,
        logger=logger,
        clock=clock,
        connector=connector,
        persistence=persistence,
        guard=guard,
    )
