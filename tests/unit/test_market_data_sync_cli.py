from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from src.application import market_data_sync
from src.application.market_data import MarketDataSyncResult
from src.application.market_data_sync import build_parser
from src.market_data import (
    MarketDataQualityReport,
    QualityStatus,
    Timeframe,
)


_FROM = datetime(2024, 1, 1, tzinfo=timezone.utc)
_TO = datetime(2024, 1, 2, tzinfo=timezone.utc)
_RANGE_ARGS = ["--from-utc", "2024-01-01", "--to-utc", "2024-01-02"]


def test_sync_cli_parses_date_only_bounds_as_utc():
    args = build_parser().parse_args(_RANGE_ARGS)

    assert args.from_utc == _FROM
    assert args.to_utc == _TO


def test_sync_cli_normalizes_offset_datetime_to_utc():
    args = build_parser().parse_args(
        [
            "--from-utc",
            "2024-01-01T07:00:00+07:00",
            "--to-utc",
            "2024-01-02T07:00:00+07:00",
        ]
    )

    assert args.from_utc == _FROM
    assert args.to_utc == _TO


def test_sync_cli_rejects_timezone_naive_datetime():
    with pytest.raises(SystemExit):
        build_parser().parse_args(
            [
                "--from-utc",
                "2024-01-01T07:00:00",
                "--to-utc",
                "2024-01-02",
            ]
        )


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["--from-utc", "2024-01-01"],
        ["--to-utc", "2024-01-02"],
        ["--from-utc", "2025-01-01", "--to-utc", "2024-01-01"],
        ["--mode", "incremental", *_RANGE_ARGS],
        ["--symbol", "EURUSD", *_RANGE_ARGS],
        ["--timeframe", "M5", *_RANGE_ARGS],
    ],
)
def test_sync_cli_requires_one_explicit_xauusd_m1_range(arguments):
    with pytest.raises(SystemExit):
        market_data_sync.main(arguments)


def _install_sync_cli_fakes(
    monkeypatch,
    *,
    status: QualityStatus,
    expected_count: int | None,
    missing_count: int | None,
    unexpected_count: int | None,
    calendar=None,
    sync_chunk_bars: int = 3000,
):
    calls = {}
    report = MarketDataQualityReport(
        symbol="XAUUSD.f",
        timeframe=Timeframe.M1,
        candle_count=1,
        gaps=(),
        calendar_configured=calendar is not None,
        status=status,
        expected_candle_count=expected_count,
        missing_candle_count=missing_count,
        unexpected_candle_count=unexpected_count,
        reasons=(
            ("Broker trading calendar is not configured.",)
            if status == QualityStatus.INCONCLUSIVE
            else (
                ("1 expected candle(s) are missing.",)
                if status == QualityStatus.FAIL
                else ()
            )
        ),
        persistence_verified=True,
    )

    class FakeConnector:
        def __init__(self, **kwargs):
            calls["connector_kwargs"] = kwargs

        def connect(self):
            return True

        def shutdown(self):
            calls["shutdown"] = True

    class FakeRepository:
        def close(self):
            calls["repository_closed"] = True

    class FakeService:
        def __init__(self, **kwargs):
            calls["service_kwargs"] = kwargs

        def sync_range(self, **kwargs):
            calls["range"] = kwargs
            return MarketDataSyncResult(
                run_id="run-123",
                symbol=kwargs["symbol"],
                timeframe=kwargs["timeframe"],
                from_utc=kwargs["from_utc"],
                to_utc=kwargs["to_utc"],
                chunks_completed=1,
                bars_received=1,
                bars_in_store=1,
                quality_report=report,
                first_candle_open_utc=_FROM,
                last_candle_open_utc=_FROM,
            )

    class FakeConfigManager:
        def load(self):
            return SimpleNamespace(
                app_settings=SimpleNamespace(
                    mt5_login=None,
                    mt5_password=None,
                    mt5_server="Broker-Server",
                    mt5_path=None,
                ),
                market_data_config=SimpleNamespace(
                    symbol="XAUUSD.f",
                    calendar=calendar,
                    sync_chunk_bars=sync_chunk_bars,
                ),
            )

    monkeypatch.setattr(market_data_sync, "load_dotenv", lambda: None)
    monkeypatch.setattr(market_data_sync, "ConfigManager", FakeConfigManager)
    monkeypatch.setattr(market_data_sync, "MT5Connector", FakeConnector)
    monkeypatch.setattr(
        market_data_sync,
        "SQLiteCandleRepository",
        FakeRepository,
    )
    monkeypatch.setattr(
        market_data_sync,
        "HistoricalMarketDataService",
        FakeService,
    )
    return calls


def test_sync_cli_uses_configured_symbol_and_m1_and_persists_report(
    monkeypatch,
    capsys,
):
    calls = _install_sync_cli_fakes(
        monkeypatch,
        status=QualityStatus.PASS,
        expected_count=1,
        missing_count=0,
        unexpected_count=0,
        calendar=object(),
        sync_chunk_bars=120,
    )

    assert market_data_sync.main(_RANGE_ARGS) == 0

    assert calls["range"] == {
        "symbol": "XAUUSD.f",
        "timeframe": Timeframe.M1,
        "from_utc": _FROM,
        "to_utc": _TO,
        "chunk_duration": timedelta(hours=2),
    }
    assert calls["service_kwargs"]["source_id"] == "Broker-Server"
    assert calls["shutdown"]
    assert calls["repository_closed"]
    output = capsys.readouterr().out
    assert "Data quality: PASS" in output
    assert "Persistence verification: PASS" in output
    assert "Market-data run run-123" in output


def test_sync_cli_returns_inconclusive_without_broker_calendar(
    monkeypatch,
    capsys,
):
    calls = _install_sync_cli_fakes(
        monkeypatch,
        status=QualityStatus.INCONCLUSIVE,
        expected_count=None,
        missing_count=None,
        unexpected_count=None,
    )

    assert market_data_sync.main(_RANGE_ARGS) == 2

    assert calls["shutdown"]
    assert calls["repository_closed"]
    output = capsys.readouterr().out
    assert "Data quality: INCONCLUSIVE" in output
    assert "Broker trading calendar is not configured." in output


def test_sync_cli_returns_failure_and_explains_missing_expected_bars(
    monkeypatch,
    capsys,
):
    _install_sync_cli_fakes(
        monkeypatch,
        status=QualityStatus.FAIL,
        expected_count=2,
        missing_count=1,
        unexpected_count=0,
        calendar=object(),
    )

    assert market_data_sync.main(_RANGE_ARGS) == 1

    output = capsys.readouterr().out
    assert "Data quality: FAIL" in output
    assert "missing=1" in output
