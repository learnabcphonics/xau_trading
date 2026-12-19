# Configuration

[`ConfigLoader`](../src/core/config/loader.py) reads YAML files into raw
dictionaries. [`ConfigManager`](../src/core/config/manager.py) coordinates
source precedence, merges values, and constructs typed configuration objects.
[`converters.py`](../src/core/config/converters.py) handles type conversion,
[`validators.py`](../src/core/config/validators.py) validates the resulting
settings, and [`exceptions.py`](../src/core/config/exceptions.py) defines
configuration-specific errors.
YAML files are merged in this order:

1. `config/base.yaml`
2. Domain files in this order: `market_data.yaml`, `research.yaml`,
   `strategy.yaml`, `backtesting.yaml`, `risk.yaml`, `execution.yaml`,
   `monitoring.yaml`
3. `config/environments/<APP_ENV>.yaml` (`development` by default)

The YAML files group related settings under `mt5`, `market_data`, `risk`, and
`execution`. `RiskConfig`, `MarketDataConfig`, and `ExecutionConfig` are owned
by their respective domains, with their defaults defined in `risk.yaml`,
`market_data.yaml`, and `execution.yaml`. `AppSettings` contains only
application-level settings such as MT5 connection values and runtime paths.
Domain settings are YAML-only: environment variables, `SecretProvider`, and
CLI overrides cannot change risk, execution, or market-data values. Attempts
to override them from those sources raise `ConfigValidationError`.

For `AppSettings`, values returned by an injected `SecretProvider`, recognized
application environment variables, and CLI overrides are applied after YAML,
in that order. The research, strategy,
backtesting, and monitoring files reserve the planned locations for those
subsystems; their schemas will be added with those features. Secrets should be
supplied through the provider or environment, not committed to YAML. Unknown
keys and invalid values are reported rather than silently ignored.

The application entry point loads `.env` explicitly before asking
`ConfigManager` to read application-setting overrides. Importing settings
modules does not load environment files or otherwise mutate process state.

`ConfigManager.load()` returns typed app, risk, execution, and market-data
configuration objects. Entry points can select the domains they need or inject
sources directly:

```python
config = ConfigManager().load(
    cli_overrides={"mt5": {"server": "demo-server"}}
)
settings = config.app_settings
risk_config = config.risk_config
execution_config = config.execution_config
market_data_config = config.market_data_config
```

`market_data.yaml` owns the Market Data settings: symbol, optional price
precision, sync request chunk size, and broker calendar. `price_digits: null`
uses the precision reported by MT5. The MVP CLI uses M1; its UTC range is
provided for each sync rather than stored as static configuration.

Market-data backtest completeness requires `market_data.calendar`. Use the
broker-confirmed IANA timezone, weekly local-time sessions, full-day holidays,
and optional per-date session overrides. An override with `sessions: []`
marks a full-day closure; multiple sessions can represent a daily break or an
early close. Each session must open and close on the same local date. Do not
guess the broker timezone or session hours: without a confirmed calendar, MT5
range sync stores its data but reports `INCONCLUSIVE` and the service will not
return that range for backtesting.
