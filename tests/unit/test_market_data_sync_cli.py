from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from src.application import market_data_sync
from src.application.market_data import MarketDataSyncResult
from src.application.market_data_sync import build_parser
from src.market_data import Timeframe


def test_sync_cli_parses_date_only_as_utc():
    args = build_parser().parse_args(["--from-utc", "2024-01-01"])

    assert args.from_utc == datetime(2024, 1, 1, tzinfo=timezone.utc)
    assert args.mode == "range"


def test_sync_cli_normalizes_offset_datetime_to_utc():
    args = build_parser().parse_args(
        ["--from-utc", "2024-01-01T07:00:00+07:00"]
    )

    assert args.from_utc == datetime(2024, 1, 1, tzinfo=timezone.utc)


def test_sync_cli_rejects_timezone_naive_datetime():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--from-utc", "2024-01-01T07:00:00"])


def test_sync_cli_parses_range_end_as_utc():
    args = build_parser().parse_args(
        [
            "--from-utc",
            "2024-01-01",
            "--to-utc",
            "2025-01-01",
        ]
    )

    assert args.from_utc == datetime(2024, 1, 1, tzinfo=timezone.utc)
    assert args.to_utc == datetime(2025, 1, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "arguments",
    [
        ["--mode", "incremental", "--from-utc", "2024-01-01"],
        ["--mode", "incremental", "--to-utc", "2025-01-01"],
        [
            "--from-utc",
            "2025-01-01",
            "--to-utc",
            "2024-01-01",
        ],
    ],
)
def test_sync_cli_rejects_incompatible_range_bounds(arguments):
    with pytest.raises(SystemExit):
        market_data_sync.main(arguments)


def test_sync_cli_rejects_removed_history_bridge_flag():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--history-bridge"])


def _install_sync_cli_fakes(
    monkeypatch,
    oldest,
    bars_received=1,
    bars_in_store=1,
    first_candle_open_utc=None,
    last_candle_open_utc=None,
):
    calls = {}
    result = MarketDataSyncResult(
        symbol="XAUUSD.f",
        timeframe=Timeframe.M1,
        from_utc=datetime(2024, 1, 1, tzinfo=timezone.utc),
        to_utc=datetime(2025, 1, 1, tzinfo=timezone.utc),
        chunks_completed=1,
        bars_received=bars_received,
        bars_in_store=bars_in_store,
        first_candle_open_utc=(
            first_candle_open_utc
            if first_candle_open_utc is not None
            else (
                datetime(2024, 1, 1, tzinfo=timezone.utc)
                if bars_in_store
                else None
            )
        ),
        last_candle_open_utc=(
            last_candle_open_utc
            if last_candle_open_utc is not None
            else (
                datetime(2025, 1, 1, tzinfo=timezone.utc)
                if bars_in_store
                else None
            )
        ),
    )

    class FakeConnector:
        def __init__(self, **_: object):
            pass

        def connect(self):
            return True

        def shutdown(self):
            calls["shutdown"] = True

        def get_oldest_candle_time(self, symbol, timeframe):
            calls["oldest_requested"] = (symbol, timeframe)
            return oldest

    class FakeRepository:
        def close(self):
            calls["repository_closed"] = True

    class FakeService:
        def __init__(self, **_: object):
            pass

        def backfill(self, **kwargs):
            calls["range"] = kwargs
            return MarketDataSyncResult(
                symbol=kwargs["symbol"],
                timeframe=kwargs["timeframe"],
                from_utc=kwargs["from_utc"],
                to_utc=kwargs["to_utc"],
                chunks_completed=1,
                bars_received=bars_received,
                bars_in_store=bars_in_store,
                first_candle_open_utc=(
                    first_candle_open_utc
                    if first_candle_open_utc is not None
                    else (kwargs["from_utc"] if bars_in_store else None)
                ),
                last_candle_open_utc=(
                    last_candle_open_utc
                    if last_candle_open_utc is not None
                    else (kwargs["to_utc"] if bars_in_store else None)
                ),
            )

        def sync_incremental(self, **kwargs):
            calls["incremental"] = kwargs
            return result

    class FakeConfigManager:
        def __init__(self):
            pass

        def load(self):
            return SimpleNamespace(
                app_settings=SimpleNamespace(
                    mt5_login=None,
                    mt5_password=None,
                    mt5_server=None,
                    mt5_path=None,
                ),
                market_data_config=SimpleNamespace(symbol="XAUUSD.f"),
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


def test_sync_cli_range_defaults_to_oldest_available_history(monkeypatch, capsys):
    oldest = datetime(2023, 5, 1, tzinfo=timezone.utc)
    calls = _install_sync_cli_fakes(monkeypatch, oldest)

    assert market_data_sync.main(["--timeframe", "M1"]) == 0

    assert calls["oldest_requested"] == ("XAUUSD.f", Timeframe.M1)
    assert calls["range"]["from_utc"] == oldest
    assert calls["range"]["to_utc"] is not None
    assert calls["shutdown"]
    assert calls["repository_closed"]
    assert "Range sync XAUUSD.f M1" in capsys.readouterr().out


def test_sync_cli_range_passes_requested_utc_bounds(monkeypatch, capsys):
    calls = _install_sync_cli_fakes(
        monkeypatch,
        datetime(2023, 5, 1, tzinfo=timezone.utc),
    )
    expected_start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    expected_end = datetime(2025, 1, 1, tzinfo=timezone.utc)

    assert market_data_sync.main(
        [
            "--symbol",
            "XAUUSD.f",
            "--timeframe",
            "M1",
            "--from-utc",
            "2024-01-01",
            "--to-utc",
            "2025-01-01",
        ]
    ) == 0

    assert calls["range"]["from_utc"] == expected_start
    assert calls["range"]["to_utc"] == expected_end
    assert "oldest_requested" not in calls
    capsys.readouterr()


def test_sync_cli_reports_when_stored_coverage_starts_after_requested_range(
    monkeypatch,
    capsys,
):
    first_candle = datetime(2026, 9, 8, 8, 37, tzinfo=timezone.utc)
    last_candle = datetime(2026, 12, 17, 23, 58, tzinfo=timezone.utc)
    _install_sync_cli_fakes(
        monkeypatch,
        datetime(2026, 9, 8, 8, 37, tzinfo=timezone.utc),
        first_candle_open_utc=first_candle,
        last_candle_open_utc=last_candle,
    )

    assert market_data_sync.main(
        [
            "--from-utc",
            "2021-01-01",
            "--to-utc",
            "2026-12-18",
        ]
    ) == 0

    output = capsys.readouterr().out
    assert (
        "Actual stored candle opens: "
        "[2026-09-08T08:37:00+00:00, 2026-12-17T23:58:00+00:00]."
    ) in output
    assert (
        "requested range starts at 2021-01-01T00:00:00+00:00, but the "
        "earliest stored candle is 2026-09-08T08:37:00+00:00"
    ) in output
    assert "no candles were stored earlier within this range" in output
    assert "Configure a market-session calendar" in output


def test_sync_cli_incremental_uses_latest_stored_data(monkeypatch, capsys):
    calls = _install_sync_cli_fakes(
        monkeypatch,
        datetime(2023, 5, 1, tzinfo=timezone.utc),
    )

    assert market_data_sync.main(["--mode", "incremental"]) == 0

    assert "incremental" in calls
    assert calls["incremental"]["symbol"] == "XAUUSD.f"
    assert calls["incremental"]["timeframe"] == Timeframe.M1
    assert calls["incremental"]["lookback"] == timedelta(days=1)
    assert "oldest_requested" not in calls
    assert "Incremental sync XAUUSD.f M1" in capsys.readouterr().out


def test_sync_cli_fails_when_no_candles_are_returned_or_stored(
    monkeypatch,
    capsys,
):
    oldest = datetime(2024, 1, 1, tzinfo=timezone.utc)
    _install_sync_cli_fakes(
        monkeypatch,
        oldest,
        bars_received=0,
        bars_in_store=0,
    )

    assert market_data_sync.main(["--timeframe", "M1"]) == 1

    captured = capsys.readouterr()
    assert "MT5 returned no candles" in captured.err
    assert captured.out == ""
