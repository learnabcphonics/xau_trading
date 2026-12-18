from src.core.errors import CoreError


class ConfigError(ValueError, CoreError):
    """Base class for configuration loading and validation errors."""


class ConfigLoadError(ConfigError):
    """Raised when a configuration source cannot be read or parsed."""


class ConfigValidationError(ConfigError):
    """Raised when configuration values are missing or invalid."""
