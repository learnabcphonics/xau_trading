
xau_trading/
│
├── config/
│   ├── base.yaml
│   ├── environments/
│   │   ├── development.yaml
│   │   ├── testing.yaml
│   │   ├── research.yaml
│   │   ├── backtest.yaml
│   │   ├── paper.yaml
│   │   └── live.yaml
│   ├── market_data.yaml
│   ├── research.yaml
│   ├── strategy.yaml
│   ├── backtesting.yaml
│   ├── risk.yaml
│   ├── execution.yaml
│   └── monitoring.yaml
│
├── data/
│   ├── market/
│   │   └── market_data.sqlite3  # generated local candle store
│   ├── backtests/
│   ├── cache/
│   └── state/
│
├── logs/
├── runs/
│   ├── research/
│   └── backtests/
│
├── src/
│   ├── __init__.py
│   ├── application/
│   │   ├── __init__.py
│   │   ├── market_data.py
│   │   ├── market_data_sync.py
│   │   └── trading.py
│   │
│   ├── core/
│   │   ├── config/
│   │   │   ├── __init__.py
│   │   │   ├── settings.py
│   │   │   ├── loader.py
│   │   │   ├── manager.py
│   │   │   ├── converters.py
│   │   │   ├── validators.py
│   │   │   └── exceptions.py
│   │   ├── logging/
│   │   │   ├── __init__.py
│   │   │   └── logger.py
│   │   ├── errors/
│   │   │   ├── __init__.py
│   │   │   └── exceptions.py
│   │   ├── time/
│   │   │   ├── __init__.py
│   │   │   └── clock.py
│   │   ├── database/
│   │   │   ├── __init__.py
│   │   │   └── sqlite.py
│   │   ├── adapters/
│   │   │   ├── __init__.py
│   │   │   ├── base.py
│   │   │   ├── mt5_connector.py
│   │   │   ├── mt5_session.py
│   │   │   ├── mt5_market_data.py
│   │   │   └── mt5_execution.py
│   │   ├── security/
│   │   ├── events/
│   │   └── container.py
│   │
│   ├── market_data/
│   │   ├── __init__.py
│   │   ├── models.py
│   │   ├── ports.py
│   │   ├── quality.py
│   │   └── repositories/
│   │       ├── __init__.py
│   │       └── sqlite_candle_repository.py
│   ├── execution/
│   │   ├── __init__.py
│   │   ├── models.py
│   │   └── ports.py
│   ├── research/
│   ├── strategy/
│   │   ├── __init__.py
│   │   ├── base.py
│   │   └── models.py
│   ├── backtesting/
│   │   ├── __init__.py
│   │   ├── engine.py
│   │   └── models.py
│   ├── risk/
│   ├── monitoring/
│   └── bootstrap/
│       ├── __init__.py
│       └── application.py
│
├── scripts/
├── tests/
│   ├── unit/
│   ├── integration/
│   └── fixtures/
│
├── notebooks/
├── docs/
│   ├── architecture/
│   ├── specifications/
│   └── research/
│
├── .env.example
├── .gitignore
├── pyproject.toml
├── requirements.txt
├── README.md
└── main.py

`tests/unit` covers individual components, `tests/integration` verifies
collaboration between risk components and SQLite, and `tests/fixtures`
contains shared test helpers.

`src/core/config` responsibilities:

| Component | Responsibility | Must not do |
|---|---|---|
| `settings.py` | Define typed application settings structures | Read files or environment variables |
| `loader.py` | Read YAML and return raw dictionaries | Choose source precedence |
| `manager.py` | Select sources, merge and normalize values, construct typed settings | Contain domain business rules |
| `converters.py` | Convert raw values to declared types | Validate business constraints |
| `validators.py` | Validate required fields and configuration values | Read configuration sources |
| `exceptions.py` | Define configuration-specific exceptions | Load or process configuration |
| `__init__.py` | Export the public configuration API | Initialize global configuration |

Configuration flow: YAML is read by `ConfigLoader`; `ConfigManager` merges YAML
sources and constructs typed settings. `RiskConfig`, `ExecutionConfig`, and
`MarketDataConfig` are sourced only from YAML; attempts to override them through
environment variables, a secret provider, or CLI overrides are rejected.
`SecretProvider`, environment variables, and CLI overrides can supply
`AppSettings` values only. `.env` loading belongs to application bootstrap,
not the config models. `AppSettings` contains application-level settings only.

`src/bootstrap/application.py` is the composition root: it loads configuration
and constructs the connector, risk repository, and risk guard. The
`ApplicationContainer` in `src/core/container.py` holds these dependencies and
closes their resources when the application stops.

`src/application/trading.py` owns the trading-cycle and sync-only use cases,
including their scheduling and lifecycle against the composed container.
`main.py` validates the run options, builds the container through bootstrap,
and delegates execution to the application layer.

`src/core/time` contains shared UTC normalization, date-boundary, timestamp
conversion, server-offset, and history-window helpers used by adapters and
domain modules. Its `Clock` interface has `SystemClock` for live operation and
`SimulationClock` for deterministic, forward-only backtests; it does not own
broker session calendars or candle boundaries.

`src/core/database` responsibilities:

| Component | Responsibility | Must not do |
|---|---|---|
| `sqlite.py` | Own SQLite connections, sessions, transactions, and namespaced migrations | Define domain tables or business queries |
| `__init__.py` | Export `SQLiteDatabase` and the `Migration` type | Open connections or initialize schemas |

Core database code provides storage infrastructure; domain repositories such
as `src/risk/repositories/RiskRepository` own their tables and queries.

`src/core/errors` responsibilities:

| Component | Responsibility | Must not do |
|---|---|---|
| `exceptions.py` | Define the common `CoreError` base and shared infrastructure errors | Contain domain-specific validation or recovery logic |
| `__init__.py` | Export common core error types | Construct or handle errors |

`AdapterError` and `PersistenceError` remain compatible with existing
`RuntimeError` handling; configuration-specific errors retain their
`ValueError` compatibility through `ConfigError`.

`src/market_data` owns read-only market-data types and provider contracts.
`models.py` defines `MarketDataConfig`, symbol specifications, and validated
UTC `Candle` values with a canonical `close_time_utc`. The MVP supports the
fixed-duration intraday `Timeframe`s M1, M5, M15, M30, H1, and H4; D1/W1 are
deferred until broker session and DST boundaries are modeled. `ports.py`
defines the `MarketDataProvider` interface for symbol specifications and
historical candles. Providers accept aware UTC query ranges and return only
complete, chronologically ordered candles; unavailable or malformed source
data is reported explicitly. Source gaps are preserved and never filled
implicitly. The domain does not own MT5 session lifecycle or order submission.
`MT5MarketDataAdapter` implements this contract using the shared `MT5Session`
and the injected application clock.
`TradingCalendarConfig` describes a broker-confirmed IANA timezone, weekly
same-day sessions, full-day holidays, and optional per-date session overrides
(including an empty session list for a full-day closure). The schedule is used
to generate the expected UTC candle-open grid for the requested interval.
`analyze_market_data_quality` compares that grid to stored candle opens and
reports missing and unexpected bars. It does not fill or synthesize candles.
The calendar is intentionally unset until the actual broker schedule is
confirmed; without it, a sync is `INCONCLUSIVE`, not a data-quality pass.
Unknown or ambiguous/nonexistent local session boundaries are rejected.
`SQLiteCandleRepository` persists the exact symbol/timeframe bars returned by
the provider in `data/market/market_data.sqlite3`, keyed by symbol, timeframe,
and UTC open time. `HistoricalMarketDataService.fetch_and_store` performs an
explicit fetch-and-save but does not certify a dataset. `load_stored` only
returns an exact range with a latest `PASS` manifest; incomplete or
inconclusive ranges cannot be selected as backtest input through this service.
Re-imports update matching source bars, while missing bars remain missing. The
MVP does not resample M1 into higher timeframes.
`HistoricalMarketDataService.sync_range` requires an explicit UTC interval.
The MVP CLI uses the configured MT5 symbol and M1 only. Requests are chunked
internally and overlap by one timeframe so complete bars at chunk boundaries
are retained. After fetching, the service reloads the interval and checks that
the persisted candle values exactly match the fetched source. It then compares
the stored opens to the calendar-derived expected grid. A report is `PASS` only
when the calendar is configured, there are no expected opens missing or extra
bars, and persistence verification passes. It is `FAIL` for completeness or
persistence mismatches, and `INCONCLUSIVE` when no broker calendar is
configured. Each completed run is recorded in `market_data_sync_runs` with
source/server, UTC bounds, counts, status, calendar timezone, and a calendar
configuration fingerprint and bounded samples of missing/unexpected opens.
A `RUNNING` manifest is written before fetching; an interrupted run therefore
blocks loading the range as backtest input until a later full sync passes. A
sync report cannot prove MT5 has history beyond what its terminal makes
available. There is no incremental sync or automatic resume; rerunning a range
fetches it again and upserts corrected source bars.

```powershell
python -m src.application.market_data_sync `
  --from-utc 2024-01-01T00:00:00Z --to-utc 2025-01-01T00:00:00Z
```

The CLI exits `0` for `PASS`, `1` for `FAIL`, and `2` for `INCONCLUSIVE`.
Both bounds are required so the requested dataset is reproducible. MT5 only
returns bars currently available to the terminal, subject to terminal history
limits.

`src/strategy` defines the strategy input/output contract. `StrategyContext`
contains one symbol/timeframe's strictly ordered, completed candles and an
aware UTC evaluation time. `Strategy.evaluate()` validates that returned
long/short signals match the context symbol, strategy identity, and evaluation
instant.
Strategies do not receive candles that are incomplete or later than the
evaluation time; execution and fill timing belong to the backtesting or
application layers.

`src/backtesting` runs strategies over completed fixed-duration intraday
candles using a forward-only `SimulationClock`. Signals are evaluated at
candle close and filled at the next candle open; reversals close and open at that next open,
and any remaining position is liquidated at the final close. OHLC is treated
as bid data; spread, slippage, and per-unit commissions are included in fills
and portfolio equity. The initial engine uses a fixed position quantity and
does not connect to MT5 or submit broker orders.

`src/execution` owns `ExecutionConfig`, order intents/results, position and
closed-trade models, and the `ExecutionProvider` contract for account
preflight, order submission, position queries/closes, and closed-position
history. It does not call broker SDKs or manage terminal sessions.
`MT5ExecutionAdapter` implements this contract and retains account identity
checks and the explicit `allow_live_trading` guard before order submission.

`src/core/adapters` owns broker-specific implementations. `MT5Session` alone
initializes, checks, and shuts down the terminal; `MT5MarketDataAdapter` and
`MT5ExecutionAdapter` share that session. `MT5Connector` remains a compatibility
facade that delegates to these adapters and preserves the existing application
entry points.
