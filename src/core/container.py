from __future__ import annotations

import logging
from dataclasses import dataclass

from src.core.adapters.mt5_connector import MT5Connector
from src.core.config.manager import ApplicationConfig
from src.core.time import Clock
from src.risk.guard import RiskGuard
from src.risk.repositories import RiskRepository


@dataclass
class ApplicationContainer:
    application_config: ApplicationConfig
    logger: logging.Logger
    clock: Clock
    connector: MT5Connector
    persistence: RiskRepository
    guard: RiskGuard

    def close(self) -> None:
        try:
            self.connector.shutdown()
        finally:
            self.persistence.close()
