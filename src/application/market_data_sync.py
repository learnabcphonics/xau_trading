from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from typing import Sequence

from dotenv import load_dotenv

from src.application.market_data import HistoricalMarketDataService
from src.core.adapters import MT5Connector
from src.core.config.manager import ConfigManager
from src.core.time import SystemClock
from src.market_data import Timeframe
from src.market_data.repositories import SQLiteCandleRepository


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Backfill MT5 candles on first run, then incrementally sync that "
            "symbol/timeframe on later runs."
        )
    )
    parser.add_argument(
        "--symbol",
        help="MT5 symbol; defaults to market_data.symbol from YAML.",
    )
    parser.add_argument(
        "--timeframe",
        choices=[timeframe.value for timeframe in Timeframe],
        default=Timeframe.M1.value,
        help="Native MT5 timeframe to sync (default: M1).",
    )
    parser.add_argument(
        "--from-utc",
        type=_parse_utc_datetime,
        help=(
            "Optional start bound for the initial backfill. If omitted, use the "
            "oldest candle available in the MT5 terminal."
        ),
    )
    parser.add_argument(
        "--lookback-days",
        type=float,
        default=1.0,
        help="Overlap on incremental runs for revised or late bars (default: 1).",
    )
    parser.add_argument(
        "--chunk-bars",
        type=int,
        default=3000,
        help="Approximate time span per MT5 request (default: 3000 bars; minimum: 2).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.lookback_days <= 0:
        parser.error("--lookback-days must be greater than zero.")
    if args.chunk_bars < 2:
        parser.error("--chunk-bars must be at least 2.")

    timeframe = Timeframe(args.timeframe)
    chunk_duration = timeframe.duration * args.chunk_bars
    load_dotenv()
    config = ConfigManager().load()
    settings = config.app_settings
    symbol = args.symbol or config.market_data_config.symbol
    clock = SystemClock()
    connector = MT5Connector(
        login=settings.mt5_login,
        password=settings.mt5_password,
        server=settings.mt5_server,
        path=settings.mt5_path,
        allow_live_trading=False,
        history_reference_symbol=symbol,
        clock=clock,
    )
    repository: SQLiteCandleRepository | None = None
    try:
        if not connector.connect():
            raise RuntimeError("Could not connect to MetaTrader 5.")
        repository = SQLiteCandleRepository()
        service = HistoricalMarketDataService(
            provider=connector,
            repository=repository,
            clock=clock,
        )
        result = service.sync(
            symbol=symbol,
            timeframe=timeframe,
            initial_from_utc=args.from_utc,
            lookback=timedelta(days=args.lookback_days),
            chunk_duration=chunk_duration,
        )
        print(
            f"Synced {result.symbol} {result.timeframe.value}: "
            f"{result.bars_received} bars fetched across "
            f"{result.chunks_completed} chunks; "
            f"{result.bars_in_store} bars stored in range "
            f"[{result.from_utc.isoformat()}, {result.to_utc.isoformat()}]."
        )
    finally:
        try:
            if repository is not None:
                repository.close()
        finally:
            connector.shutdown()
    return 0


def _parse_utc_datetime(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(
            "Expected an ISO date or datetime."
        ) from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        if len(value) == 10:
            return parsed.replace(tzinfo=timezone.utc)
        raise argparse.ArgumentTypeError(
            "Datetime values must include a UTC offset; date-only values are UTC."
        )
    return parsed.astimezone(timezone.utc)


if __name__ == "__main__":
    raise SystemExit(main())
