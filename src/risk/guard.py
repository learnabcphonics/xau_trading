from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from math import isfinite
from typing import Callable, Optional

from src.execution import (
    ClosedPositionSummary,
    OpenPositionInfo,
    OrderSide,
    TradeIntent,
)
from src.core.adapters.mt5_connector import MT5Connector
from src.market_data import SymbolInfo
from .models import AccountRiskSnapshot, RiskConfig, RiskDecision
from .position_sizing import calc_position_size_strict, is_valid_stop_loss
from .repositories import RiskRepository
from src.core.time import (
    Clock,
    SystemClock,
    ensure_utc,
    from_unix_millis_utc,
    history_window_utc,
    utc_day_start,
)


def _close_time_to_utc(close_time_msc: int) -> Optional[datetime]:
    """Chuyển timestamp mili-giây đóng deal sang datetime UTC."""
    if close_time_msc is None or close_time_msc <= 0:
        return None
    return from_unix_millis_utc(close_time_msc)


def _count_consecutive_losses(closed_positions: list[ClosedPositionSummary]) -> int:
    streak = 0
    for position in sorted(closed_positions, key=lambda item: item.close_time_msc, reverse=True):
        if position.net_pnl < 0:
            streak += 1
        else:
            break
    return streak


def _estimate_position_risk_money(
    pos: OpenPositionInfo,
    symbol_info: Optional[SymbolInfo],
) -> Optional[float]:
    """Ước lượng rủi ro còn lại (tiền tài khoản) của 1 vị thế đang mở nếu có SL bất lợi."""
    if pos.sl is None or pos.price_open is None or pos.volume is None:
        return None
    values = (pos.sl, pos.price_open, pos.volume)
    if not all(isfinite(float(value)) for value in values):
        return None
    if pos.sl <= 0 or pos.price_open <= 0 or pos.volume <= 0:
        return None

    if pos.side == OrderSide.BUY and pos.sl >= pos.price_open:
        return 0.0
    if pos.side == OrderSide.SELL and pos.sl <= pos.price_open:
        return 0.0

    price_distance = abs(float(pos.price_open) - float(pos.sl))
    if symbol_info is None:
        return None
    if (
        not isfinite(float(symbol_info.tick_size))
        or not isfinite(float(symbol_info.tick_value))
        or symbol_info.tick_size <= 0
        or symbol_info.tick_value <= 0
    ):
        return None

    ticks = price_distance / float(symbol_info.tick_size)
    return ticks * float(symbol_info.tick_value) * float(pos.volume)


def _estimate_new_trade_risk_money(
    lot: float,
    intent: TradeIntent,
    symbol_info: SymbolInfo,
) -> float:
    """Ước lượng rủi ro tiền tệ của lệnh mới dự kiến mở."""
    price_distance = abs(float(intent.entry_price) - float(intent.stop_loss))
    if price_distance <= 0 or symbol_info.tick_size <= 0 or symbol_info.tick_value <= 0 or lot <= 0:
        return 0.0
    ticks = price_distance / float(symbol_info.tick_size)
    return ticks * float(symbol_info.tick_value) * float(lot)


def _estimate_required_margin(
    lot: float,
    intent: TradeIntent,
    margin_calculator: Optional[Callable[[TradeIntent, float], float]],
) -> float:
    """Tính margin lệnh qua connector; không cho phép bỏ qua khi thiếu kết quả."""
    if margin_calculator is None:
        raise RuntimeError("Chưa cấu hình bộ tính margin từ broker.")
    required_margin = float(margin_calculator(intent, lot))
    if not isfinite(required_margin) or required_margin <= 0:
        raise RuntimeError("Broker không trả về margin cần thiết hợp lệ.")
    return required_margin


def _resolve_free_margin(connector: MT5Connector) -> float:
    """Lấy free margin thực từ broker; lỗi dữ liệu phải dừng đánh giá rủi ro."""
    return connector.get_free_margin()


class RiskGuard:
    """Đánh giá giới hạn rủi ro và tính lot trước khi gửi lệnh."""

    def __init__(
        self,
        config: RiskConfig,
        persistence: Optional[RiskRepository] = None,
        account_key: str = "default",
        magic: int = 0,
        margin_calculator: Optional[Callable[[TradeIntent, float], float]] = None,
        clock: Optional[Clock] = None,
    ) -> None:
        if config.max_drawdown_pct > 0 and persistence is None:
            raise ValueError("Persistent storage is required when max_drawdown_pct is enabled.")
        self.config = config
        self.persistence = persistence
        self.account_key = account_key
        self.magic = int(magic)
        self.margin_calculator = margin_calculator
        self.clock = clock if clock is not None else SystemClock()

    def build_snapshot(
        self,
        connector: MT5Connector,
        magic: int,
        symbol: Optional[str] = None,
        now_utc: Optional[datetime] = None,
        expect_closed_positions: bool = False,
        symbol_info_resolver: Optional[Callable[[str], Optional[SymbolInfo]]] = None,
    ) -> AccountRiskSnapshot:
        if self.persistence is not None and int(magic) != self.magic:
            raise ValueError("RiskGuard magic must match the configured persistence scope.")

        eval_time = (
            ensure_utc(now_utc)
            if now_utc is not None
            else ensure_utc(self.clock.now_utc())
        )
        day_start = utc_day_start(eval_time)

        balance, equity = connector.get_account_metrics()
        free_margin = _resolve_free_margin(connector)

        magic_open_positions: list[OpenPositionInfo] = connector.get_open_positions(
            symbol=None,
            magic=magic,
        )
        symbol_open_count = (
            sum(1 for pos in magic_open_positions if pos.symbol == symbol)
            if symbol
            else len(magic_open_positions)
        )

        open_risk_money = 0.0
        unquantified_open_risk_count = 0
        for pos in magic_open_positions:
            pos_sym_info = symbol_info_resolver(pos.symbol) if callable(symbol_info_resolver) else None
            position_risk = _estimate_position_risk_money(pos, pos_sym_info)
            if position_risk is None:
                unquantified_open_risk_count += 1
            else:
                open_risk_money += position_risk

        base_capital = float(equity) if float(equity) > 0 else float(balance)
        open_risk_pct = round((open_risk_money / base_capital) * 100.0, 4) if base_capital > 0 else 0.0

        sync_start_utc, end_utc = history_window_utc(
            lookback_days=self.config.lookback_days,
            forward_minutes=self.config.forward_minutes,
            now_utc=eval_time,
        )
        query_start_utc = min(day_start, sync_start_utc)
        if self.persistence is not None:
            watermark_msc = self.persistence.get_history_watermark_msc(
                self.account_key,
                magic,
            )
            if watermark_msc is None:
                query_start_utc = datetime(1970, 1, 1, tzinfo=timezone.utc)
            else:
                watermark_utc = from_unix_millis_utc(max(0, watermark_msc - 1000))
                query_start_utc = min(query_start_utc, watermark_utc)
        upper_bound_utc = end_utc if end_utc >= eval_time else eval_time + timedelta(minutes=5)

        magic_closed_positions: list[ClosedPositionSummary] = connector.get_closed_positions_by_magic(
            magic=magic,
            from_utc=query_start_utc,
            to_utc=upper_bound_utc,
            symbol=None,
        )
        unreconciled_tickets: list[Optional[int]] = []
        missing_persisted_positions: set[int] = set()
        if self.persistence is not None:
            open_position_ids = {
                position_id
                for position in magic_open_positions
                for position_id in (position.ticket, position.position_id)
            }
            history_position_ids = {
                item.position_id for item in magic_closed_positions
            }
            unreconciled_tickets = self.persistence.get_unreconciled_execution_tickets(
                account_key=self.account_key,
                magic=magic,
                symbol=symbol,
                open_position_ids=open_position_ids,
                history_position_ids=history_position_ids,
            )
            expected_persisted_ids = self.persistence.get_closed_position_ids_in_window(
                account_key=self.account_key,
                magic=magic,
                from_utc=query_start_utc,
                to_utc=upper_bound_utc,
            )
            missing_persisted_positions = expected_persisted_ids - history_position_ids
        history_synced = (
            not (len(magic_closed_positions) == 0 and expect_closed_positions)
            and not unreconciled_tickets
            and not missing_persisted_positions
        )

        if self.persistence is not None:
            day_start_equity, peak_equity = self.persistence.sync_equity(
                account_key=self.account_key,
                magic=magic,
                equity=float(equity),
                open_risk_pct=open_risk_pct,
                now_utc=eval_time,
            )
            consecutive_losses = self.persistence.sync_closed_positions(
                account_key=self.account_key,
                magic=magic,
                closed_positions=magic_closed_positions,
                now_utc=eval_time,
                history_synced=history_synced,
            )
        else:
            consecutive_losses = _count_consecutive_losses(magic_closed_positions)
            peak_equity = float(equity)
            day_start_equity = (
                float(balance) if float(balance) > 0 else float(equity)
            )

        daily_realized_pnl = 0.0
        for item in magic_closed_positions:
            closed_dt = _close_time_to_utc(item.close_time_msc)
            if closed_dt is not None and day_start <= closed_dt <= upper_bound_utc:
                daily_realized_pnl += float(item.net_pnl)

        realized_pnl = round(daily_realized_pnl, 4)
        unrealized_pnl = round(float(equity) - float(balance), 4)

        note: Optional[str] = None
        if missing_persisted_positions:
            position_text = ", ".join(
                str(position_id) for position_id in sorted(missing_persisted_positions)
            )
            note = f"MT5 history thiếu các vị thế đã lưu trong DB: {position_text}."
        elif unreconciled_tickets:
            ticket_text = ", ".join(
                "unknown" if ticket is None else str(ticket)
                for ticket in unreconciled_tickets
            )
            note = f"History chưa đối soát các ticket execution đã lưu: {ticket_text}."
        elif not history_synced:
            note = "Chưa thấy deal đóng trong cache lịch sử MT5 tại thời điểm quét."

        return AccountRiskSnapshot(
            evaluated_at_utc=eval_time,
            day_start_utc=day_start,
            balance=balance,
            equity=equity,
            free_margin=round(free_margin, 4),
            open_positions_count=len(magic_open_positions),
            symbol_open_positions_count=symbol_open_count,
            open_risk_amount=round(open_risk_money, 4),
            open_risk_pct=open_risk_pct,
            realized_pnl=realized_pnl,
            unrealized_pnl=unrealized_pnl,
            history_synced=history_synced,
            closed_positions_count=len(magic_closed_positions),
            consecutive_losses=consecutive_losses,
            note=note,
            peak_equity=peak_equity,
            day_start_equity=day_start_equity,
            unquantified_open_risk_count=unquantified_open_risk_count,
        )

    def evaluate_trade(
        self,
        intent: TradeIntent,
        symbol_info: SymbolInfo,
        snapshot: AccountRiskSnapshot,
    ) -> RiskDecision:
        decision = self._evaluate_trade(intent, symbol_info, snapshot)
        if self.persistence is None:
            return decision

        decision_id = self.persistence.record_decision(
            account_key=self.account_key,
            magic=self.magic,
            intent=intent,
            decision=decision,
            config=self.config,
        )
        return replace(decision, decision_id=decision_id)

    def _evaluate_trade(
        self,
        intent: TradeIntent,
        symbol_info: SymbolInfo,
        snapshot: AccountRiskSnapshot,
    ) -> RiskDecision:
        now_dt = ensure_utc(snapshot.evaluated_at_utc)
        target_symbol = intent.symbol or symbol_info.symbol

        if not snapshot.history_synced:
            return RiskDecision(
                allowed=False,
                lot=0.0,
                reason="Lịch sử lệnh đóng chưa đồng bộ cache MT5.",
                evaluated_at_utc=now_dt,
                snapshot=snapshot,
            )

        if snapshot.unquantified_open_risk_count > 0:
            return RiskDecision(
                allowed=False,
                lot=0.0,
                reason=(
                    "Không thể định lượng rủi ro của "
                    f"{snapshot.unquantified_open_risk_count} vị thế đang mở "
                    "do thiếu SL hợp lệ hoặc thông số symbol."
                ),
                evaluated_at_utc=now_dt,
                snapshot=snapshot,
            )

        if self.config.max_drawdown_pct > 0:
            peak_equity = float(snapshot.peak_equity)
            if peak_equity <= 0:
                return RiskDecision(
                    allowed=False,
                    lot=0.0,
                    reason="Không thể xác định equity đỉnh để kiểm tra giới hạn drawdown.",
                    evaluated_at_utc=now_dt,
                    snapshot=snapshot,
                )
            drawdown_pct = max(
                0.0,
                (peak_equity - float(snapshot.equity)) / peak_equity * 100.0,
            )
            if drawdown_pct >= self.config.max_drawdown_pct:
                return RiskDecision(
                    allowed=False,
                    lot=0.0,
                    reason=(
                        f"Đã chạm giới hạn drawdown từ equity đỉnh "
                        f"({drawdown_pct:.2f}% >= {self.config.max_drawdown_pct:.2f}%)."
                    ),
                    evaluated_at_utc=now_dt,
                    snapshot=snapshot,
                )

        if (
            self.config.max_consecutive_losses > 0
            and snapshot.consecutive_losses >= self.config.max_consecutive_losses
        ):
            return RiskDecision(
                allowed=False,
                lot=0.0,
                reason=(
                    f"Đã đạt giới hạn chuỗi thua liên tiếp "
                    f"({snapshot.consecutive_losses}/{self.config.max_consecutive_losses})."
                ),
                evaluated_at_utc=now_dt,
                snapshot=snapshot,
            )

        if self.config.max_open_positions > 0 and snapshot.open_positions_count >= self.config.max_open_positions:
            return RiskDecision(
                allowed=False,
                lot=0.0,
                reason=(
                    f"Đã đạt giới hạn vị thế mở tối đa "
                    f"({snapshot.open_positions_count}/{self.config.max_open_positions})."
                ),
                evaluated_at_utc=now_dt,
                snapshot=snapshot,
            )

        if (
            self.config.max_positions_per_symbol > 0
            and snapshot.symbol_open_positions_count >= self.config.max_positions_per_symbol
        ):
            return RiskDecision(
                allowed=False,
                lot=0.0,
                reason=(
                    f"Đã đạt giới hạn vị thế mở tối đa cho {target_symbol} "
                    f"({snapshot.symbol_open_positions_count}/{self.config.max_positions_per_symbol})."
                ),
                evaluated_at_utc=now_dt,
                snapshot=snapshot,
            )

        if (
            self.config.max_spread_points > 0
            and symbol_info.spread_points > self.config.max_spread_points
        ):
            return RiskDecision(
                allowed=False,
                lot=0.0,
                reason=(
                    f"Spread vượt ngưỡng cho phép "
                    f"({symbol_info.spread_points} > {self.config.max_spread_points} points)."
                ),
                evaluated_at_utc=now_dt,
                snapshot=snapshot,
            )

        pnl_to_check = (
            snapshot.realized_pnl + snapshot.unrealized_pnl
            if self.config.include_unrealized_in_daily_loss
            else snapshot.realized_pnl
        )
        base_capital = float(snapshot.day_start_equity)
        if base_capital <= 0:
            base_capital = float(snapshot.balance)
        if base_capital <= 0:
            base_capital = float(snapshot.equity)
        max_loss_amount = base_capital * (self.config.max_daily_loss_pct / 100.0)

        if max_loss_amount > 0 and pnl_to_check <= -max_loss_amount:
            return RiskDecision(
                allowed=False,
                lot=0.0,
                reason=(
                    f"Đã chạm giới hạn lỗ ngày từ {snapshot.day_start_utc.strftime('%Y-%m-%d %H:%M UTC')} "
                    f"({pnl_to_check:.2f} <= -{max_loss_amount:.2f})."
                ),
                evaluated_at_utc=now_dt,
                snapshot=snapshot,
            )

        if not is_valid_stop_loss(
            entry_price=intent.entry_price,
            stop_loss=intent.stop_loss,
            side=intent.side,
        ):
            return RiskDecision(
                allowed=False,
                lot=0.0,
                reason=(
                    f"Stop loss không hợp lệ cho lệnh {intent.side.value} "
                    f"(entry={intent.entry_price}, sl={intent.stop_loss})."
                ),
                evaluated_at_utc=now_dt,
                snapshot=snapshot,
            )

        lot = calc_position_size_strict(
            equity=snapshot.equity,
            entry_price=intent.entry_price,
            stop_loss=intent.stop_loss,
            symbol_info=symbol_info,
            risk_per_trade_pct=self.config.risk_per_trade_pct,
            side=intent.side,
        )
        if lot is None or lot <= 0:
            return RiskDecision(
                allowed=False,
                lot=0.0,
                reason="Không thể tính khối lượng hợp lệ từ thông số tài khoản/symbol.",
                evaluated_at_utc=now_dt,
                snapshot=snapshot,
            )

        if self.config.max_total_open_risk_pct > 0 and base_capital > 0:
            new_trade_risk_money = _estimate_new_trade_risk_money(lot, intent, symbol_info)
            projected_open_risk_pct = (
                (snapshot.open_risk_amount + new_trade_risk_money) / base_capital
            ) * 100.0
            if projected_open_risk_pct > self.config.max_total_open_risk_pct:
                return RiskDecision(
                    allowed=False,
                    lot=0.0,
                    reason=(
                        f"Vượt giới hạn tổng rủi ro mở "
                        f"({projected_open_risk_pct:.2f}% > {self.config.max_total_open_risk_pct:.2f}%)."
                    ),
                    evaluated_at_utc=now_dt,
                    snapshot=snapshot,
                )

        try:
            required_margin = _estimate_required_margin(
                lot,
                intent,
                self.margin_calculator,
            )
        except RuntimeError as error:
            return RiskDecision(
                allowed=False,
                lot=0.0,
                reason=f"Không thể xác minh margin cần thiết; chặn lệnh: {error}",
                evaluated_at_utc=now_dt,
                snapshot=snapshot,
            )
        usable_free_margin = float(snapshot.free_margin) * (
            1.0 - max(0.0, min(95.0, float(self.config.min_free_margin_buffer_pct))) / 100.0
        )
        if required_margin > usable_free_margin:
            return RiskDecision(
                allowed=False,
                lot=0.0,
                reason=(
                    f"Không đủ free margin an toàn cho {lot:.2f} lot "
                    f"(cần ~{required_margin:.2f}, khả dụng sau buffer {usable_free_margin:.2f})."
                ),
                evaluated_at_utc=now_dt,
                snapshot=snapshot,
            )

        return RiskDecision(
            allowed=True,
            lot=lot,
            reason="Đạt điều kiện rủi ro.",
            evaluated_at_utc=now_dt,
            snapshot=snapshot,
        )