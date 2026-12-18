from src.core.config.exceptions import ConfigError
from src.core.errors import AdapterError, CoreError, PersistenceError


def test_core_errors_share_a_base_and_preserve_builtin_compatibility() -> None:
    errors_and_legacy_types = (
        (ConfigError("invalid configuration"), ValueError),
        (AdapterError("broker unavailable"), RuntimeError),
        (PersistenceError("database unavailable"), RuntimeError),
    )

    for error, legacy_type in errors_and_legacy_types:
        assert isinstance(error, CoreError)
        assert isinstance(error, legacy_type)
