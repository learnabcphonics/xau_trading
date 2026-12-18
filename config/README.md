# Configuration

[`ConfigLoader`](../src/core/config/loader.py) reads YAML files into raw
dictionaries. [`ConfigManager`](../src/core/config/manager.py) coordinates
source precedence, merges values, and constructs typed configuration objects.
[`converters.py`](../src/core/config/converters.py) handles type conversion,
[`validators.py`](../src/core/config/validators.py) validates the resulting
settings, and [`exceptions.py`](../src/core/config/exceptions.py) defines
configuration-specific errors.
Settings are merged in this order, with later sources taking precedence:

1. `config/base.yaml`
2. Domain files in this order: `market_data.yaml`, `research.yaml`,
   `strategy.yaml`, `backtesting.yaml`, `risk.yaml`, `execution.yaml`,
   `monitoring.yaml`
3. `config/environments/<APP_ENV>.yaml` (`development` by default)
4. Values returned by an injected `SecretProvider`
5. Recognized environment variables
6. CLI overrides passed to `ConfigManager.load()`

The YAML files group related settings under `mt5`, `market_data`, `risk`, and
`execution`. `RiskConfig`, `MarketDataConfig`, and `ExecutionConfig` are owned
by their respective domains, with their defaults defined in `risk.yaml`,
`market_data.yaml`, and `execution.yaml`. `AppSettings` contains only
application-level settings such as MT5 connection values and runtime paths.
Domain settings are not duplicated in `AppSettings`; recognized environment
variables and CLI arguments remain explicit overrides. The research, strategy,
backtesting, and monitoring files reserve the planned locations for those
subsystems; their schemas will be added with those features. Secrets should be
supplied through the provider or environment, not committed to YAML. Unknown
keys and invalid values are reported rather than silently ignored.

The application entry point loads `.env` explicitly before asking
`ConfigManager` to read environment overrides. Importing settings modules does
not load environment files or otherwise mutate process state.

`ConfigManager.load()` returns typed app, risk, execution, and market-data
configuration objects. Entry points can select the domains they need or inject
sources directly:

```python
config = ConfigManager().load(
    cli_overrides={"market_data": {"symbol": "XAUUSD.f"}}
)
settings = config.app_settings
risk_config = config.risk_config
execution_config = config.execution_config
market_data_config = config.market_data_config
```
