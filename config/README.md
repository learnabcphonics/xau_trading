# Configuration

The YAML files in this directory are loaded by
[`ConfigManager`](../src/core/config/manager.py), which creates one validated
[`AppSettings`](../src/core/config/settings.py) object for the application.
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
`execution`. The research, strategy, backtesting, and monitoring files reserve
the planned locations for those subsystems; their schemas will be added with
those features. Secrets should be supplied through the provider or environment,
not committed to YAML. Unknown keys and invalid values are reported rather than
silently ignored.

Existing startup code can continue using `AppSettings.from_env()`. Other entry
points can inject configuration sources directly:

```python
settings = ConfigManager().load(cli_overrides={"symbol": "XAUUSD.f"})
```
