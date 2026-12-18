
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
│   ├── backtests/
│   └── cache/
│
├── logs/
├── runs/
│   ├── research/
│   └── backtests/
│
├── src/
│   ├── __init__.py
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
│   │   ├── time/
│   │   │   ├── __init__.py
│   │   │   └── clock.py
│   │   ├── database/
│   │   │   ├── __init__.py
│   │   │   └── sqlite.py
│   │   ├── security/
│   │   ├── events/
│   │   └── container.py
│   │
│   ├── market_data/
│   │   ├── __init__.py
│   │   ├── models.py
│   │   └── ports.py
│   ├── execution/
│   │   ├── __init__.py
│   │   ├── models.py
│   │   └── ports.py
│   ├── research/
│   ├── strategy/
│   ├── backtesting/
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

Configuration flow: YAML is read by `ConfigLoader`; `ConfigManager` merges it
with environment, secret-provider, and CLI overrides, then converts and
validates the resulting settings. `.env` loading belongs to the application
bootstrap, not the config models. `RiskConfig` remains owned by `src/risk`.

`src/bootstrap/application.py` is the composition root: it loads configuration
and constructs the connector, risk repository, and risk guard. The
`ApplicationContainer` in `src/core/container.py` holds these dependencies and
closes their resources when the application stops.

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

`src/market_data` owns read-only market-data types and provider contracts.
`models.py` defines typed symbol specifications and quotes, while `ports.py`
defines the `MarketDataProvider` interface. It does not own MT5 session
lifecycle or order submission. The current `MT5Connector` implements this
contract alongside execution; split concrete MT5 adapters only after their
shared terminal-session lifecycle has an explicit owner.

`src/execution` owns order intents/results, position and closed-trade models,
and the `ExecutionProvider` contract for account preflight, order submission,
position queries/closes, and closed-position history. It does not call broker
SDKs or manage terminal sessions. `MT5Connector` currently implements both
the market-data and execution contracts while owning the shared terminal
session. Account identity checks and the explicit `allow_live_trading` guard
remain enforced before order submission.
