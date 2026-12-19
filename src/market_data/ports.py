from __future__ import annotations

from collections.abc import Sequence
from abc import ABC, abstractmethod
from datetime import datetime

from .models import Candle, MarketDataSyncManifest, SymbolInfo, Timeframe


class MarketDataProvider(ABC):
    @abstractmethod
    def get_symbol_info(self, symbol: str) -> SymbolInfo:
        """Return symbol trading specifications and its current bid/ask."""

    @abstractmethod
    def get_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        from_utc: datetime,
        to_utc: datetime,
    ) -> list[Candle]:
        """Return complete bars with open >= from and close <= to; do not fill gaps."""

class CandleRepository(ABC):
    @abstractmethod
    def record_sync_manifest(self, manifest: MarketDataSyncManifest) -> None:
        """Persist the outcome and provenance of a completed range sync."""

    @abstractmethod
    def get_verified_sync_manifest(
        self,
        source_id: str,
        symbol: str,
        timeframe: Timeframe,
        from_utc: datetime,
        to_utc: datetime,
    ) -> MarketDataSyncManifest | None:
        """Return a successful manifest for this exact series and UTC range."""

    @abstractmethod
    def upsert_candles(self, candles: Sequence[Candle]) -> int:
        """Persist source candles without changing their timeframe or filling gaps."""

    @abstractmethod
    def get_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        from_utc: datetime,
        to_utc: datetime,
    ) -> list[Candle]:
        """Load stored candles whose open times are inside the UTC interval."""

    @abstractmethod
    def get_latest_open_time(
        self,
        symbol: str,
        timeframe: Timeframe,
    ) -> datetime | None:
        """Return the latest stored candle open time for one series."""

    @abstractmethod
    def count_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        from_utc: datetime,
        to_utc: datetime,
    ) -> int:
        """Count stored candles without loading them into memory."""

    @abstractmethod
    def get_candle_time_bounds(
        self,
        symbol: str,
        timeframe: Timeframe,
        from_utc: datetime,
        to_utc: datetime,
    ) -> tuple[datetime | None, datetime | None]:
        """Return first and last stored candle open times in the UTC interval."""
