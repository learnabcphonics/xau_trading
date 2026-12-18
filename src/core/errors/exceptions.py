class CoreError(Exception):
    """Base class for expected errors surfaced by application layers."""


class AdapterError(RuntimeError, CoreError):
    """An external-system adapter could not complete an operation."""


class PersistenceError(RuntimeError, CoreError):
    """A persistence operation could not complete."""
