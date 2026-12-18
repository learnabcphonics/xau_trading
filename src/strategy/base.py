from __future__ import annotations

from abc import ABC, abstractmethod

from .models import StrategyContext, StrategySignal


class Strategy(ABC):
    @property
    @abstractmethod
    def name(self) -> str:
        """Return the stable identifier persisted with generated decisions."""

    def evaluate(self, context: StrategyContext) -> StrategySignal | None:
        if not self.name.strip():
            raise ValueError("Strategy name must not be empty.")

        signal = self._evaluate(context)
        if signal is None:
            return None
        if signal.symbol != context.symbol:
            raise ValueError("Strategy signal symbol must match its context.")
        if signal.strategy_name != self.name:
            raise ValueError("Strategy signal name must match its strategy.")
        if signal.generated_at_utc != context.as_of_utc:
            raise ValueError(
                "Strategy signal timestamp must match the context evaluation time."
            )
        return signal

    @abstractmethod
    def _evaluate(self, context: StrategyContext) -> StrategySignal | None:
        """Evaluate only the completed candles supplied in the context."""