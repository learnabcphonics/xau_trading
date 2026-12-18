from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Sequence

from src.core.time import SimulationClock
from src.market_data import Candle
from src.strategy import (
    SignalDirection,
    Strategy,
    StrategyContext,
    StrategySignal,
)

from .models import (
    BacktestConfig,
    BacktestResult,
    BacktestTrade,
    EquityPoint,
)


@dataclass(frozen=True)
class _OpenPosition:
    direction: SignalDirection
    signal_time_utc: datetime
    entry_time_utc: datetime
    entry_price: float
    entry_commission: float


class BacktestEngine:
    """Run a single-position backtest using bid-based OHLC candles."""

    def __init__(self, config: BacktestConfig) -> None:
        self.config = config

    def run(
        self,
        strategy: Strategy,
        candles: Sequence[Candle],
    ) -> BacktestResult:
        bars = tuple(candles)
        if not bars:
            raise ValueError("Backtest requires at least one candle.")
        if not strategy.name.strip():
            raise ValueError("Strategy name must not be empty.")
        self._validate_candles(bars)

        symbol = bars[0].symbol
        timeframe = bars[0].timeframe
        clock = SimulationClock(bars[0].open_time_utc)
        cash_balance = self.config.initial_cash
        position: _OpenPosition | None = None
        pending_signal: StrategySignal | None = None
        trades: list[BacktestTrade] = []
        equity_curve = [
            EquityPoint(
                time_utc=clock.now_utc(),
                cash_balance=cash_balance,
                equity=cash_balance,
            )
        ]

        for index, candle in enumerate(bars):
            clock.advance_to(candle.open_time_utc)

            if pending_signal is not None:
                if position is not None and position.direction != pending_signal.direction:
                    cash_balance = self._close_position(
                        position,
                        candle,
                        candle.open_time_utc,
                        candle.open,
                        cash_balance,
                        trades,
                    )
                    position = None
                if position is None:
                    position = self._open_position(
                        pending_signal,
                        candle,
                    )
                    cash_balance -= position.entry_commission
                pending_signal = None

            candle_close_utc = candle.close_time_utc
            clock.advance_to(candle_close_utc)

            is_last_candle = index == len(bars) - 1
            if is_last_candle:
                if position is not None:
                    cash_balance = self._close_position(
                        position,
                        candle,
                        candle_close_utc,
                        candle.close,
                        cash_balance,
                        trades,
                    )
                    position = None
                equity = cash_balance
            else:
                equity = self._mark_to_market(position, candle, cash_balance)

            equity_curve.append(
                EquityPoint(
                    time_utc=clock.now_utc(),
                    cash_balance=cash_balance,
                    equity=equity,
                )
            )

            if not is_last_candle:
                context = StrategyContext(
                    symbol=symbol,
                    timeframe=timeframe,
                    candles=bars[: index + 1],
                    as_of_utc=clock.now_utc(),
                )
                pending_signal = strategy.evaluate(context)

        return BacktestResult(
            strategy_name=strategy.name,
            symbol=symbol,
            timeframe=timeframe,
            initial_cash=self.config.initial_cash,
            final_cash=cash_balance,
            trades=tuple(trades),
            equity_curve=tuple(equity_curve),
        )

    def _validate_candles(self, candles: tuple[Candle, ...]) -> None:
        first = candles[0]
        previous_close_utc: datetime | None = None
        for candle in candles:
            if candle.symbol != first.symbol:
                raise ValueError("Backtest candles must use one symbol.")
            if candle.timeframe != first.timeframe:
                raise ValueError("Backtest candles must use one timeframe.")
            if (
                previous_close_utc is not None
                and candle.open_time_utc < previous_close_utc
            ):
                raise ValueError(
                    "Backtest candles must be chronological and non-overlapping."
                )
            previous_close_utc = candle.close_time_utc

    def _open_position(
        self,
        signal: StrategySignal,
        candle: Candle,
    ) -> _OpenPosition:
        spread = candle.spread_points * self.config.point_size
        slippage = self.config.slippage_points * self.config.point_size
        if signal.direction == SignalDirection.LONG:
            entry_price = candle.open + spread + slippage
        else:
            entry_price = candle.open - slippage

        return _OpenPosition(
            direction=signal.direction,
            signal_time_utc=signal.generated_at_utc,
            entry_time_utc=candle.open_time_utc,
            entry_price=entry_price,
            entry_commission=self.config.quantity * self.config.commission_per_unit,
        )

    def _close_position(
        self,
        position: _OpenPosition,
        candle: Candle,
        time_utc: datetime,
        raw_price: float,
        cash_balance: float,
        trades: list[BacktestTrade],
    ) -> float:
        spread = candle.spread_points * self.config.point_size
        slippage = self.config.slippage_points * self.config.point_size
        if position.direction == SignalDirection.LONG:
            exit_price = raw_price - slippage
            gross_pnl = (exit_price - position.entry_price) * self.config.quantity
        else:
            exit_price = raw_price + spread + slippage
            gross_pnl = (position.entry_price - exit_price) * self.config.quantity

        exit_commission = self.config.quantity * self.config.commission_per_unit
        total_commission = position.entry_commission + exit_commission
        net_pnl = gross_pnl - total_commission
        trades.append(
            BacktestTrade(
                direction=position.direction,
                signal_time_utc=position.signal_time_utc,
                entry_time_utc=position.entry_time_utc,
                exit_time_utc=time_utc,
                quantity=self.config.quantity,
                entry_price=position.entry_price,
                exit_price=exit_price,
                gross_pnl=gross_pnl,
                commission=total_commission,
                net_pnl=net_pnl,
            )
        )
        return cash_balance + gross_pnl - exit_commission

    def _mark_to_market(
        self,
        position: _OpenPosition | None,
        candle: Candle,
        cash_balance: float,
    ) -> float:
        if position is None:
            return cash_balance

        spread = candle.spread_points * self.config.point_size
        slippage = self.config.slippage_points * self.config.point_size
        if position.direction == SignalDirection.LONG:
            liquidation_price = candle.close - slippage
            unrealized_pnl = (
                liquidation_price - position.entry_price
            ) * self.config.quantity
        else:
            liquidation_price = candle.close + spread + slippage
            unrealized_pnl = (
                position.entry_price - liquidation_price
            ) * self.config.quantity
        estimated_exit_commission = (
            self.config.quantity * self.config.commission_per_unit
        )
        return cash_balance + unrealized_pnl - estimated_exit_commission
