from __future__ import annotations

import argparse
from datetime import datetime, timezone
from typing import Sequence

from dotenv import load_dotenv

from src.application.market_data import HistoricalMarketDataService
from src.core.adapters import MT5Connector
from src.core.config.manager import ConfigManager
from src.core.time import SystemClock
from src.market_data import QualityStatus, Timeframe
from src.market_data.repositories import SQLiteCandleRepository


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Fetch XAUUSD M1 bars from the configured MT5 broker for an "
            "explicit UTC range and validate session coverage."
        )
    )
    parser.add_argument(
        "--from-utc",
        type=_parse_utc_datetime,
        required=True,
        help=(
            "Inclusive range start. Date-only values are UTC; datetime values "
            "must include an explicit UTC offset."
        ),
    )
    parser.add_argument(
        "--to-utc",
        type=_parse_utc_datetime,
        required=True,
        help=(
            "Inclusive range end. Date-only values are UTC midnight; "
            "datetime values must include an explicit UTC offset."
        ),
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.from_utc > args.to_utc:
        parser.error("--from-utc must be earlier than or equal to --to-utc.")

    timeframe = Timeframe.M1
    load_dotenv()
    config = ConfigManager().load()
    settings = config.app_settings
    symbol = config.market_data_config.symbol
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
            calendar=config.market_data_config.calendar,
            source_id=settings.mt5_server or "MT5-configured-server",
        )
        result = service.sync_range(
            symbol=symbol,
            timeframe=timeframe,
            from_utc=args.from_utc,
            to_utc=args.to_utc,
            chunk_duration=(
                timeframe.duration
                * config.market_data_config.sync_chunk_bars
            ),
        )
        print(
            f"Market-data run {result.run_id} "
            f"({result.symbol} {result.timeframe.value}): "
            f"{result.bars_received} bars fetched across "
            f"{result.chunks_completed} chunks; "
            f"{result.bars_in_store} bars stored in range "
            f"[{result.from_utc.isoformat()}, {result.to_utc.isoformat()}]."
        )
        report = result.quality_report
        print(
            f"Data quality: {report.status.value}; "
            f"expected={report.expected_candle_count}, "
            f"stored={report.candle_count}, "
            f"missing={report.missing_candle_count}, "
            f"unexpected={report.unexpected_candle_count}."
        )
        print(
            "Persistence verification: "
            + (
                "PASS."
                if report.persistence_verified
                else "FAIL."
                if report.persistence_verified is False
                else "NOT RUN."
            )
        )
        for reason in report.reasons:
            print(f"Reason: {reason}")
        if (
            result.first_candle_open_utc is not None
            and result.last_candle_open_utc is not None
        ):
            print(
                "Actual stored candle opens: "
                f"[{result.first_candle_open_utc.isoformat()}, "
                f"{result.last_candle_open_utc.isoformat()}]."
            )
        if report.missing_candle_samples:
            print(
                "Missing candle opens (first 20): "
                + ", ".join(
                    timestamp.isoformat()
                    for timestamp in report.missing_candle_samples
                )
            )
        if report.unexpected_candle_samples:
            print(
                "Unexpected candle opens (first 20): "
                + ", ".join(
                    timestamp.isoformat()
                    for timestamp in report.unexpected_candle_samples
                )
            )
        if report.status == QualityStatus.FAIL:
            return 1
        if report.status == QualityStatus.INCONCLUSIVE:
            return 2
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
