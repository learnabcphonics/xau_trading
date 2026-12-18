from __future__ import annotations

import argparse
import sys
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
            "Range-sync MT5 candle history or incrementally update stored data."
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
        "--mode",
        choices=("range", "incremental"),
        default="range",
        help=(
            "Sync mode: range (default; full available history unless bounded) "
            "or incremental (update from the latest stored candle)."
        ),
    )
    parser.add_argument(
        "--from-utc",
        type=_parse_utc_datetime,
        help=(
            "Inclusive range start. Date-only values are UTC; if omitted in "
            "range mode, use the oldest candle available in MT5."
        ),
    )
    parser.add_argument(
        "--to-utc",
        type=_parse_utc_datetime,
        help=(
            "Range end (defaults to current UTC time). Date-only values are UTC. "
            "Only valid in range mode."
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
    if args.mode == "incremental" and (
        args.from_utc is not None
        or args.to_utc is not None
    ):
        parser.error(
            "--from-utc and --to-utc can only be used with --mode range."
        )
    if (
        args.mode == "range"
        and args.from_utc is not None
        and args.to_utc is not None
        and args.from_utc > args.to_utc
    ):
        parser.error("--from-utc must be earlier than or equal to --to-utc.")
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
        if args.mode == "range":
            range_start = args.from_utc
            if range_start is None:
                range_start = connector.get_oldest_candle_time(symbol, timeframe)
                if range_start is None:
                    raise ValueError(
                        f"MT5 has no available {timeframe.value} candles "
                        f"for '{symbol}'."
                    )
            range_end = args.to_utc or clock.now_utc()
            if range_start > range_end:
                raise ValueError(
                    "from_utc must be earlier than or equal to to_utc."
                )
            result = service.backfill(
                symbol=symbol,
                timeframe=timeframe,
                from_utc=range_start,
                to_utc=range_end,
                chunk_duration=chunk_duration,
            )
        else:
            result = service.sync_incremental(
                symbol=symbol,
                timeframe=timeframe,
                lookback=timedelta(days=args.lookback_days),
                chunk_duration=chunk_duration,
            )
        if result.bars_received == 0 and result.bars_in_store == 0:
            print(
                "Error: MT5 returned no candles for the requested range and "
                "no candles are stored. Check terminal history availability, "
                "chart history limits, symbol, and requested dates.",
                file=sys.stderr,
            )
            return 1
        print(
            f"{args.mode.capitalize()} sync {result.symbol} "
            f"{result.timeframe.value}: "
            f"{result.bars_received} bars fetched across "
            f"{result.chunks_completed} chunks; "
            f"{result.bars_in_store} bars stored in range "
            f"[{result.from_utc.isoformat()}, {result.to_utc.isoformat()}]."
        )
        if result.first_candle_open_utc is None:
            if result.last_candle_open_utc is not None or result.bars_in_store:
                raise RuntimeError(
                    "Stored candle coverage bounds are inconsistent."
                )
        elif result.last_candle_open_utc is None:
            raise RuntimeError("Stored candle coverage bounds are inconsistent.")
        else:
            print(
                "Actual stored candle opens: "
                f"[{result.first_candle_open_utc.isoformat()}, "
                f"{result.last_candle_open_utc.isoformat()}]."
            )
            if result.first_candle_open_utc > result.from_utc:
                print(
                    "Warning: requested range starts at "
                    f"{result.from_utc.isoformat()}, but the earliest stored "
                    f"candle is {result.first_candle_open_utc.isoformat()}; "
                    "no candles were stored earlier within this range. This "
                    "may reflect a scheduled market closure or history "
                    "unavailable from MT5. Configure a market-session calendar "
                    "to classify this gap."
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
