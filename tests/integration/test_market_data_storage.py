from datetime import datetime, time, timedelta, timezone

import pytest

from src.application.market_data import HistoricalMarketDataService
from src.core.time import SimulationClock
from src.market_data import (
    Candle,
    QualityStatus,
    MarketDataProvider,
    SymbolInfo,
    Timeframe,
    TradingCalendarConfig,
    WeeklySession,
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


def test_service_syncs_and_loads_only_the_verified_native_timeframe(tmp_path):
    open_time = datetime(2026, 12, 18, tzinfo=timezone.utc)
    provider = _FakeMarketDataProvider([_candle(open_time, Timeframe.M5)])
    repository = SQLiteCandleRepository(tmp_path / "market.sqlite3")
    calendar = TradingCalendarConfig(
        timezone="UTC",
        weekly_sessions=(
            WeeklySession(
                weekday=4,
                open_time=time(0),
                close_time=time(0, 5),
            ),
        ),
    )
    service = HistoricalMarketDataService(
        provider,
        repository,
        calendar=calendar,
    )

    result = service.sync_range(
        "XAUUSD.f",
        Timeframe.M5,
        open_time,
        open_time + timedelta(minutes=5),
        chunk_duration=timedelta(minutes=10),
    )
    assert provider.requested_timeframe == Timeframe.M5
    assert result.quality_report.status == QualityStatus.PASS
    assert service.load_stored(
        "XAUUSD.f",
        Timeframe.M5,
        open_time,
        open_time + timedelta(minutes=5),
    ) == [_candle(open_time, Timeframe.M5)]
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

    result = service.sync_range(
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

    result = service.sync_range(
        "XAUUSD.f",
        Timeframe.M1,
        from_utc=start,
        to_utc=start + timedelta(days=1),
        chunk_duration=timedelta(hours=12),
    )

    assert result.chunks_completed == 3
    assert result.bars_in_store == 2
    repository.close()


def test_range_sync_verifies_persisted_values_and_reports_gaps(tmp_path):
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    provider = _FakeMarketDataProvider(
        [_candle(start), _candle(start + timedelta(minutes=3))]
    )
    repository = SQLiteCandleRepository(tmp_path / "market.sqlite3")
    service = HistoricalMarketDataService(provider, repository)

    result = service.sync_range(
        "XAUUSD.f",
        Timeframe.M1,
        start,
        start + timedelta(minutes=5),
        chunk_duration=timedelta(minutes=5),
    )

    assert result.bars_received == result.bars_in_store == 2
    assert result.quality_report is not None
    assert result.quality_report.unclassified_gap_count == 1
    assert result.quality_report.status == QualityStatus.INCONCLUSIVE
    assert result.quality_report.persistence_verified is True
    manifest = repository.get_sync_manifest(result.run_id)
    assert manifest is not None
    assert manifest.quality_status == QualityStatus.INCONCLUSIVE.value
    repository.close()


def test_range_sync_passes_only_when_calendar_grid_and_storage_match(tmp_path):
    start = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
    end = start + timedelta(minutes=3)
    candles = [_candle(start + timedelta(minutes=minute)) for minute in range(3)]
    calendar = TradingCalendarConfig(
        timezone="UTC",
        weekly_sessions=(
            WeeklySession(
                weekday=0,
                open_time=time(9),
                close_time=time(17),
            ),
        ),
    )
    repository = SQLiteCandleRepository(tmp_path / "market.sqlite3")
    service = HistoricalMarketDataService(
        _FakeMarketDataProvider(candles),
        repository,
        calendar=calendar,
        source_id="Broker-Demo",
    )

    result = service.sync_range(
        "XAUUSD.f",
        Timeframe.M1,
        start,
        end,
        chunk_duration=timedelta(minutes=5),
    )

    assert result.quality_report.status == QualityStatus.PASS
    assert result.quality_report.persistence_verified is True
    assert result.quality_report.expected_candle_count == 3
    assert service.load_stored("XAUUSD.f", Timeframe.M1, start, end) == candles
    manifest = repository.get_sync_manifest(result.run_id)
    assert manifest is not None
    assert manifest.source_id == "Broker-Demo"
    assert manifest.quality_status == QualityStatus.PASS.value
    assert manifest.calendar_timezone == "UTC"
    assert manifest.calendar_fingerprint is not None
    assert manifest.missing_candle_samples == ()
    repository.close()


def test_range_sync_fails_when_broker_calendar_expects_missing_bar(tmp_path):
    start = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
    end = start + timedelta(minutes=3)
    calendar = TradingCalendarConfig(
        timezone="UTC",
        weekly_sessions=(
            WeeklySession(
                weekday=0,
                open_time=time(9),
                close_time=time(17),
            ),
        ),
    )
    provider = _FakeMarketDataProvider(
        [_candle(start), _candle(start + timedelta(minutes=2))]
    )
    repository = SQLiteCandleRepository(tmp_path / "market.sqlite3")
    service = HistoricalMarketDataService(
        provider,
        repository,
        calendar=calendar,
    )

    result = service.sync_range(
        "XAUUSD.f",
        Timeframe.M1,
        start,
        end,
        chunk_duration=timedelta(minutes=5),
    )

    assert result.quality_report.status == QualityStatus.FAIL
    assert result.quality_report.missing_candle_count == 1
    assert result.quality_report.persistence_verified is True
    with pytest.raises(ValueError, match="No passing market-data validation"):
        service.load_stored("XAUUSD.f", Timeframe.M1, start, end)
    manifest = repository.get_sync_manifest(result.run_id)
    assert manifest is not None
    assert manifest.missing_candle_samples == (start + timedelta(minutes=1),)
    repository.close()


def test_interrupted_sync_cannot_be_loaded_as_backtest_data(tmp_path):
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    end = start + timedelta(days=2)
    provider = _FakeMarketDataProvider(
        [_candle(start), _candle(start + timedelta(days=1))]
    )
    provider.fail_on_request = 2
    repository = SQLiteCandleRepository(tmp_path / "market.sqlite3")
    service = HistoricalMarketDataService(provider, repository)

    with pytest.raises(RuntimeError, match="temporary MT5 history failure"):
        service.sync_range(
            "XAUUSD.f",
            Timeframe.M1,
            start,
            end,
            chunk_duration=timedelta(days=1),
        )

    assert repository.count_candles("XAUUSD.f", Timeframe.M1, start, end) == 1
    with pytest.raises(ValueError, match="No passing market-data validation"):
        service.load_stored("XAUUSD.f", Timeframe.M1, start, end)
    repository.close()


def test_new_overlapping_sync_invalidates_previous_pass_until_reverified(tmp_path):
    start = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
    end = start + timedelta(minutes=3)
    candles = [_candle(start + timedelta(minutes=minute)) for minute in range(3)]
    calendar = TradingCalendarConfig(
        timezone="UTC",
        weekly_sessions=(
            WeeklySession(
                weekday=0,
                open_time=time(9),
                close_time=time(17),
            ),
        ),
    )
    repository = SQLiteCandleRepository(tmp_path / "market.sqlite3")
    first_service = HistoricalMarketDataService(
        _FakeMarketDataProvider(candles),
        repository,
        calendar=calendar,
    )
    first_result = first_service.sync_range(
        "XAUUSD.f",
        Timeframe.M1,
        start,
        end,
        chunk_duration=timedelta(minutes=5),
    )
    assert first_result.quality_report.status == QualityStatus.PASS

    failed_provider = _FakeMarketDataProvider(candles)
    failed_provider.fail_on_request = 1
    retry_service = HistoricalMarketDataService(
        failed_provider,
        repository,
        calendar=calendar,
    )
    with pytest.raises(RuntimeError, match="temporary MT5 history failure"):
        retry_service.sync_range(
            "XAUUSD.f",
            Timeframe.M1,
            start,
            end,
            chunk_duration=timedelta(minutes=5),
        )

    previous_manifest = repository.get_sync_manifest(first_result.run_id)
    assert previous_manifest is not None
    assert previous_manifest.quality_status == "STALE"
    with pytest.raises(ValueError, match="No passing market-data validation"):
        first_service.load_stored("XAUUSD.f", Timeframe.M1, start, end)
    repository.close()


def test_range_sync_marks_persistence_mismatch_as_failed(tmp_path):
    class CorruptingRepository(SQLiteCandleRepository):
        def get_candles(self, symbol, timeframe, from_utc, to_utc):
            candles = super().get_candles(symbol, timeframe, from_utc, to_utc)
            candles[0] = _candle(candles[0].open_time_utc, close=100.75)
            return candles

    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    repository = CorruptingRepository(tmp_path / "market.sqlite3")
    service = HistoricalMarketDataService(
        _FakeMarketDataProvider([_candle(start)]),
        repository,
    )

    result = service.sync_range(
        "XAUUSD.f",
        Timeframe.M1,
        start,
        start + timedelta(minutes=1),
        chunk_duration=timedelta(minutes=5),
    )

    assert result.quality_report.status == QualityStatus.FAIL
    assert result.quality_report.persistence_verified is False
    manifest = repository.get_sync_manifest(result.run_id)
    assert manifest is not None
    assert manifest.quality_status == QualityStatus.FAIL.value
    repository.close()


def test_range_sync_rejects_unordered_provider_candles(tmp_path):
    class UnorderedProvider(_FakeMarketDataProvider):
        def get_candles(self, symbol, timeframe, from_utc, to_utc):
            return list(
                reversed(
                    super().get_candles(
                        symbol,
                        timeframe,
                        from_utc,
                        to_utc,
                    )
                )
            )

    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    provider = UnorderedProvider(
        [
            _candle(start),
            _candle(start + timedelta(minutes=2)),
        ]
    )
    repository = SQLiteCandleRepository(tmp_path / "market.sqlite3")
    service = HistoricalMarketDataService(provider, repository)

    with pytest.raises(ValueError, match="strictly chronological"):
        service.sync_range(
            "XAUUSD.f",
            Timeframe.M1,
            start,
            start + timedelta(minutes=3),
            chunk_duration=timedelta(minutes=5),
        )
    repository.close()
