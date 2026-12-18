from datetime import datetime, timedelta, timezone

import pytest

from src.application.market_data import HistoricalMarketDataService
from src.core.time import SimulationClock
from src.market_data import (
    Candle,
    MarketDataProvider,
    SymbolInfo,
    Timeframe,
)
from src.market_data.repositories import SQLiteCandleRepository


def _candle(
    open_time: datetime,
    timeframe: Timeframe = Timeframe.M1,
    close: float = 100.5,
) -> Candle:
    return Candle(
        symbol="XAUUSD.f",
        timeframe=timeframe,
        open_time_utc=open_time,
        open=100.0,
        high=101.0,
        low=99.0,
        close=close,
        tick_volume=10,
        spread_points=2,
        real_volume=0,
    )


class _FakeMarketDataProvider(MarketDataProvider):
    def __init__(self, candles: list[Candle]) -> None:
        self.candles = candles
        self.requested_timeframe: Timeframe | None = None
        self.requests: list[tuple[datetime, datetime]] = []
        self.fail_on_request: int | None = None

    def get_symbol_info(self, symbol: str) -> SymbolInfo:
        raise NotImplementedError

    def get_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        from_utc: datetime,
        to_utc: datetime,
    ) -> list[Candle]:
        self.requested_timeframe = timeframe
        self.requests.append((from_utc, to_utc))
        if len(self.requests) == self.fail_on_request:
            raise RuntimeError("temporary MT5 history failure")
        return [
            candle
            for candle in self.candles
            if candle.symbol == symbol
            and candle.timeframe == timeframe
            and from_utc <= candle.open_time_utc <= to_utc
            and candle.close_time_utc <= to_utc
        ]

    def get_oldest_candle_time(
        self,
        symbol: str,
        timeframe: Timeframe,
    ) -> datetime | None:
        available = [
            candle.open_time_utc
            for candle in self.candles
            if candle.symbol == symbol and candle.timeframe == timeframe
        ]
        return min(available) if available else None


def test_repository_persists_native_timeframes_and_preserves_gaps(tmp_path):
    database_path = tmp_path / "market" / "market_data.sqlite3"
    first_time = datetime(2026, 12, 18, tzinfo=timezone.utc)
    m1_bars = [
        _candle(first_time),
        _candle(first_time + timedelta(minutes=2)),
    ]
    m5_bar = _candle(first_time, Timeframe.M5)
    repository = SQLiteCandleRepository(database_path)

    assert repository.upsert_candles([*m1_bars, m5_bar]) == 3
    repository.close()

    reopened = SQLiteCandleRepository(database_path)
    loaded_m1 = reopened.get_candles(
        "XAUUSD.f",
        Timeframe.M1,
        first_time,
        first_time + timedelta(minutes=5),
    )
    loaded_m5 = reopened.get_candles(
        "XAUUSD.f",
        Timeframe.M5,
        first_time,
        first_time + timedelta(minutes=5),
    )

    assert loaded_m1 == m1_bars
    assert loaded_m5 == [m5_bar]
    assert [bar.open_time_utc.minute for bar in loaded_m1] == [0, 2]
    assert (
        reopened.get_latest_open_time("XAUUSD.f", Timeframe.M1)
        == m1_bars[-1].open_time_utc
    )
    reopened.close()


def test_repository_upsert_updates_a_corrected_source_bar(tmp_path):
    repository = SQLiteCandleRepository(tmp_path / "market.sqlite3")
    open_time = datetime(2026, 12, 18, tzinfo=timezone.utc)

    repository.upsert_candles([_candle(open_time, close=100.5)])
    repository.upsert_candles([_candle(open_time, close=100.75)])
    loaded = repository.get_candles(
        "XAUUSD.f",
        Timeframe.M1,
        open_time,
        open_time,
    )

    assert len(loaded) == 1
    assert loaded[0].close == 100.75
    repository.close()


def test_repository_rejects_duplicate_keys_in_one_batch(tmp_path):
    repository = SQLiteCandleRepository(tmp_path / "market.sqlite3")
    open_time = datetime(2026, 12, 18, tzinfo=timezone.utc)

    with pytest.raises(ValueError, match="duplicate candle keys"):
        repository.upsert_candles(
            [_candle(open_time), _candle(open_time, close=101.0)]
        )

    assert repository.get_candles(
        "XAUUSD.f",
        Timeframe.M1,
        open_time,
        open_time,
    ) == []
    repository.close()


def test_repository_requires_aware_ordered_query_bounds(tmp_path):
    repository = SQLiteCandleRepository(tmp_path / "market.sqlite3")
    start = datetime(2026, 12, 18)
    end = datetime(2026, 12, 18, 1, tzinfo=timezone.utc)

    with pytest.raises(ValueError, match="timezone-aware"):
        repository.get_candles("XAUUSD.f", Timeframe.M1, start, end)
    with pytest.raises(ValueError, match="earlier than or equal"):
        repository.get_candles("XAUUSD.f", Timeframe.M1, end, end - timedelta(minutes=1))
    repository.close()


def test_repository_reports_actual_open_time_bounds_for_a_range(tmp_path):
    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    repository = SQLiteCandleRepository(tmp_path / "market.sqlite3")
    repository.upsert_candles(
        [
            _candle(start),
            _candle(start + timedelta(minutes=2)),
            _candle(start + timedelta(minutes=4)),
        ]
    )

    assert repository.get_candle_time_bounds(
        "XAUUSD.f",
        Timeframe.M1,
        start + timedelta(minutes=1),
        start + timedelta(minutes=3),
    ) == (
        start + timedelta(minutes=2),
        start + timedelta(minutes=2),
    )
    assert repository.get_candle_time_bounds(
        "XAUUSD.f",
        Timeframe.M1,
        start + timedelta(days=1),
        start + timedelta(days=2),
    ) == (None, None)
    repository.close()


def test_service_fetches_and_stores_the_requested_mt5_timeframe(tmp_path):
    open_time = datetime(2026, 12, 18, tzinfo=timezone.utc)
    provider = _FakeMarketDataProvider([_candle(open_time, Timeframe.M5)])
    repository = SQLiteCandleRepository(tmp_path / "market.sqlite3")
    service = HistoricalMarketDataService(provider, repository)

    fetched = service.fetch_and_store(
        "XAUUSD.f",
        Timeframe.M5,
        open_time,
        open_time + timedelta(minutes=5),
    )
    loaded = service.load_stored(
        "XAUUSD.f",
        Timeframe.M5,
        open_time,
        open_time + timedelta(minutes=5),
    )

    assert provider.requested_timeframe == Timeframe.M5
    assert fetched == loaded == [_candle(open_time, Timeframe.M5)]
    repository.close()


def test_backfill_overlaps_chunks_to_keep_bars_closed_after_each_boundary(tmp_path):
    start = datetime(2026, 12, 1, 0, 0, 30, tzinfo=timezone.utc)
    source_bars = [
        _candle(start.replace(minute=minute))
        for minute in range(1, 11)
    ]
    provider = _FakeMarketDataProvider(source_bars)
    repository = SQLiteCandleRepository(tmp_path / "market.sqlite3")
    service = HistoricalMarketDataService(provider, repository)

    result = service.backfill(
        "XAUUSD.f",
        Timeframe.M1,
        start,
        start + timedelta(minutes=10),
        chunk_duration=timedelta(minutes=3),
    )

    assert provider.requests == [
        (start, start + timedelta(minutes=3)),
        (start + timedelta(minutes=2), start + timedelta(minutes=5)),
        (start + timedelta(minutes=4), start + timedelta(minutes=7)),
        (start + timedelta(minutes=6), start + timedelta(minutes=9)),
        (start + timedelta(minutes=8), start + timedelta(minutes=10)),
    ]
    assert result.chunks_completed == 5
    assert result.bars_received == 13
    assert result.bars_in_store == 9
    assert result.first_candle_open_utc == source_bars[0].open_time_utc
    assert result.last_candle_open_utc == source_bars[-2].open_time_utc
    stored = repository.get_candles(
        "XAUUSD.f",
        Timeframe.M1,
        start,
        start + timedelta(minutes=10),
    )
    assert [candle.open_time_utc.minute for candle in stored] == list(range(1, 10))
    repository.close()


def test_sync_runs_initial_backfill_when_series_is_empty(tmp_path):
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    provider = _FakeMarketDataProvider(
        [_candle(start), _candle(start + timedelta(hours=12))]
    )
    repository = SQLiteCandleRepository(tmp_path / "market.sqlite3")
    service = HistoricalMarketDataService(
        provider,
        repository,
        clock=SimulationClock(start + timedelta(days=1)),
    )

    result = service.sync(
        "XAUUSD.f",
        Timeframe.M1,
        initial_from_utc=start,
        chunk_duration=timedelta(hours=12),
    )

    assert result.chunks_completed == 3
    assert result.bars_in_store == 2
    repository.close()


def test_range_backfill_resumes_with_the_same_requested_bounds(tmp_path):
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    end = start + timedelta(days=4)
    provider = _FakeMarketDataProvider(
        [
            _candle(start),
            _candle(start + timedelta(days=2)),
            _candle(end - timedelta(minutes=1)),
        ]
    )
    repository = SQLiteCandleRepository(tmp_path / "market.sqlite3")
    service = HistoricalMarketDataService(provider, repository)
    provider.fail_on_request = 2

    with pytest.raises(RuntimeError, match="temporary MT5 history failure"):
        service.backfill(
            "XAUUSD.f",
            Timeframe.M1,
            start,
            end,
            chunk_duration=timedelta(days=2),
        )

    progress = repository.get_backfill_progress("XAUUSD.f", Timeframe.M1)
    assert progress is not None
    provider.fail_on_request = None
    provider.requests.clear()

    result = service.backfill(
        "XAUUSD.f",
        Timeframe.M1,
        start,
        end,
        chunk_duration=timedelta(days=2),
    )

    assert provider.requests[0][0] == progress[2]
    assert result.from_utc == start
    assert result.to_utc == end
    assert result.bars_in_store == 3
    assert repository.get_backfill_progress("XAUUSD.f", Timeframe.M1) is None
    repository.close()


def test_sync_discovers_oldest_mt5_candle_when_start_is_omitted(tmp_path):
    oldest = datetime(2026, 12, 1, tzinfo=timezone.utc)
    latest = oldest + timedelta(hours=4)
    provider = _FakeMarketDataProvider(
        [
            _candle(oldest),
            _candle(latest),
        ]
    )
    repository = SQLiteCandleRepository(tmp_path / "market.sqlite3")
    service = HistoricalMarketDataService(
        provider,
        repository,
        clock=SimulationClock(latest + timedelta(minutes=1)),
    )

    result = service.sync(
        "XAUUSD.f",
        Timeframe.M1,
        chunk_duration=timedelta(hours=2),
    )

    assert result.from_utc == oldest
    assert result.to_utc == latest + timedelta(minutes=1)
    assert result.bars_in_store == 2
    repository.close()


def test_sync_resumes_interrupted_backfill_without_restarting_completed_chunks(
    tmp_path,
):
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    source_bars = [
        _candle(start),
        _candle(start + timedelta(days=2)),
        _candle(start + timedelta(days=4)),
    ]
    provider = _FakeMarketDataProvider(source_bars)
    repository = SQLiteCandleRepository(tmp_path / "market.sqlite3")
    service = HistoricalMarketDataService(provider, repository)
    provider.fail_on_request = 2

    with pytest.raises(RuntimeError, match="temporary MT5 history failure"):
        service.sync(
            "XAUUSD.f",
            Timeframe.M1,
            initial_from_utc=start,
            to_utc=start + timedelta(days=4),
            chunk_duration=timedelta(days=2),
        )

    progress = repository.get_backfill_progress("XAUUSD.f", Timeframe.M1)
    assert progress is not None
    assert repository.count_candles(
        "XAUUSD.f",
        Timeframe.M1,
        start,
        start + timedelta(days=4),
    ) == 1

    provider.fail_on_request = None
    provider.requests.clear()
    result = service.sync(
        "XAUUSD.f",
        Timeframe.M1,
        chunk_duration=timedelta(days=2),
    )

    assert provider.requests == [
        (progress[2], progress[2] + timedelta(days=2)),
        (
            progress[2] + timedelta(days=2) - timedelta(minutes=1),
            progress[1],
        ),
    ]
    assert result.chunks_completed == 2
    assert result.bars_in_store == 2
    assert repository.get_backfill_progress("XAUUSD.f", Timeframe.M1) is None
    repository.close()


def test_incremental_sync_overlaps_latest_data_and_updates_new_bars(tmp_path):
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    stored_latest = _candle(start + timedelta(days=1), close=100.5)
    repository = SQLiteCandleRepository(tmp_path / "market.sqlite3")
    repository.upsert_candles([_candle(start), stored_latest])
    provider = _FakeMarketDataProvider(
        [
            _candle(start + timedelta(days=1), close=100.75),
            _candle(start + timedelta(days=2), close=101.0),
        ]
    )
    service = HistoricalMarketDataService(
        provider,
        repository,
        clock=SimulationClock(start + timedelta(days=2, minutes=1)),
    )

    result = service.sync(
        "XAUUSD.f",
        Timeframe.M1,
        initial_from_utc=start,
        lookback=timedelta(days=1),
        chunk_duration=timedelta(days=7),
    )
    stored = service.load_stored(
        "XAUUSD.f",
        Timeframe.M1,
        start,
        start + timedelta(days=2, minutes=1),
    )

    assert result.from_utc == start
    assert result.bars_in_store == 3
    assert len(stored) == 3
    assert stored[1].close == 100.75
    assert stored[2].open_time_utc == start + timedelta(days=2)
    repository.close()


def test_sync_requires_mt5_history_when_automatic_start_is_unavailable(tmp_path):
    repository = SQLiteCandleRepository(tmp_path / "market.sqlite3")
    service = HistoricalMarketDataService(
        _FakeMarketDataProvider([]),
        repository,
        clock=SimulationClock(datetime(2026, 12, 18, tzinfo=timezone.utc)),
    )

    with pytest.raises(ValueError, match="MT5 has no available M1 candles"):
        service.sync("XAUUSD.f", Timeframe.M1)
    repository.close()
