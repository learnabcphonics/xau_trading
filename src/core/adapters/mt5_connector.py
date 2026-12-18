from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from math import isfinite
import time
from typing import Optional
import MetaTrader5 as mt5  # type: ignore[import-not-found]

from .base import (
    BaseBrokerConnector,
)
from src.execution import (
    AccountTradeMode,
    AccountTradingInfo,
    ClosedPositionSummary,
    OpenPositionInfo,
    OrderExecutionResult,
    OrderSide,
    PositionCloseResult,
    TradeIntent,
)
from src.market_data import SymbolInfo
from src.core.time import Clock, SystemClock, ensure_utc

_REFERENCE_TICK_POLL_SECONDS = 0.25
_REFERENCE_TICK_MAX_WAIT_SECONDS = 5.0


@dataclass
class _GroupedPos:
    position_id: int
    symbol: str
    magic: int
    net_pnl: float
    close_time_msc: int


class MT5Connector(BaseBrokerConnector):
    def __init__(
        self,
        login: Optional[int] = None,
        password: Optional[str] = None,
        server: Optional[str] = None,
        path: Optional[str] = None,
        allow_live_trading: bool = False,
        history_reference_symbol: Optional[str] = None,
        clock: Optional[Clock] = None,
    ) -> None:
        self.login = login
        self.password = password
        self.server = server
        self.path = path
        self.allow_live_trading = allow_live_trading
        self.history_reference_symbol = history_reference_symbol
        self.clock = clock if clock is not None else SystemClock()
        self._connected = False

    def connect(self) -> bool:
        init_kwargs: dict[str, object] = {}
        if self.path:
            init_kwargs["path"] = self.path
        if self.login is not None and self.password and self.server:
            init_kwargs["login"] = self.login
            init_kwargs["password"] = self.password
            init_kwargs["server"] = self.server

        if not mt5.initialize(**init_kwargs):  # type: ignore[attr-defined]
            self._connected = False
            return False

        self._connected = True
        return True

    def shutdown(self) -> None:
        mt5.shutdown()  # type: ignore[attr-defined]
        self._connected = False

    def is_connected(self) -> bool:
        if not self._connected:
            return False
        return mt5.terminal_info() is not None  # type: ignore[attr-defined]

    def get_account_metrics(self) -> tuple[float, float]:
        if not self.is_connected():
            raise RuntimeError("MT5 chưa kết nối.")
        acc = mt5.account_info()  # type: ignore[attr-defined]
        if acc is None:
            raise RuntimeError(f"Không đọc được account_info: {mt5.last_error()}")  # type: ignore[attr-defined]
        return float(acc.balance), float(acc.equity)

    def get_account_trading_info(self) -> AccountTradingInfo:
        if not self.is_connected():
            raise RuntimeError("MT5 chưa kết nối.")
        acc = mt5.account_info()  # type: ignore[attr-defined]
        if acc is None:
            raise RuntimeError(f"Không đọc được account_info: {mt5.last_error()}")  # type: ignore[attr-defined]

        trade_mode_value = int(getattr(acc, "trade_mode", -1))
        if trade_mode_value == int(mt5.ACCOUNT_TRADE_MODE_DEMO):  # type: ignore[attr-defined]
            trade_mode = AccountTradeMode.DEMO
        elif trade_mode_value == int(mt5.ACCOUNT_TRADE_MODE_CONTEST):  # type: ignore[attr-defined]
            trade_mode = AccountTradeMode.CONTEST
        elif trade_mode_value == int(mt5.ACCOUNT_TRADE_MODE_REAL):  # type: ignore[attr-defined]
            trade_mode = AccountTradeMode.REAL
        else:
            trade_mode = AccountTradeMode.UNKNOWN

        login = getattr(acc, "login", None)
        server = getattr(acc, "server", None)
        if not isinstance(login, int) or not isinstance(server, str) or not server:
            raise RuntimeError("MT5 không trả về login/server hợp lệ để xác minh tài khoản.")
        return AccountTradingInfo(login=login, server=server, trade_mode=trade_mode)

    def get_free_margin(self) -> float:
        if not self.is_connected():
            raise RuntimeError("MT5 chưa kết nối.")
        acc = mt5.account_info()  # type: ignore[attr-defined]
        if acc is None:
            raise RuntimeError(f"Không đọc được account_info: {mt5.last_error()}")  # type: ignore[attr-defined]
        margin_free = getattr(acc, "margin_free", None)
        if not isinstance(margin_free, (int, float)) or not isfinite(float(margin_free)):
            raise RuntimeError("MT5 không trả về free margin hợp lệ trong account_info.")
        return float(margin_free)

    def calculate_required_margin(self, intent: TradeIntent, volume: float) -> float:
        if not self.is_connected():
            raise RuntimeError("MT5 chưa kết nối.")
        if not isfinite(float(volume)) or float(volume) <= 0:
            raise ValueError("Volume phải là số hữu hạn lớn hơn 0 để tính margin.")

        order_type = (
            mt5.ORDER_TYPE_BUY  # type: ignore[attr-defined]
            if intent.side == OrderSide.BUY
            else mt5.ORDER_TYPE_SELL  # type: ignore[attr-defined]
        )
        margin = mt5.order_calc_margin(  # type: ignore[attr-defined]
            order_type,
            intent.symbol,
            float(volume),
            float(intent.entry_price),
        )
        if margin is None:
            raise RuntimeError(
                f"MT5 không tính được margin cho {intent.symbol}: {mt5.last_error()}"  # type: ignore[attr-defined]
            )
        if not isinstance(margin, (int, float)) or not isfinite(float(margin)) or float(margin) <= 0:
            raise RuntimeError(f"MT5 trả về margin không hợp lệ cho {intent.symbol}: {margin}")
        return float(margin)

    def get_symbol_info(self, symbol: str) -> SymbolInfo:
        if not self.is_connected():
            raise RuntimeError("MT5 chưa kết nối.")
        if not mt5.symbol_select(symbol, True):  # type: ignore[attr-defined]
            raise RuntimeError(f"Không kích hoạt được symbol '{symbol}': {mt5.last_error()}")  # type: ignore[attr-defined]

        info = mt5.symbol_info(symbol)  # type: ignore[attr-defined]
        tick = mt5.symbol_info_tick(symbol)  # type: ignore[attr-defined]
        if info is None or tick is None:
            raise RuntimeError(f"Không lấy được symbol_info hoặc tick cho '{symbol}'")

        tick_size = float(info.trade_tick_size)
        tick_value = (
            float(info.trade_tick_value)
            if float(info.trade_tick_value) > 0
            else float(info.trade_contract_size) * tick_size
        )
        digits = int(getattr(info, "digits", 2) or 2)

        return SymbolInfo(
            symbol=symbol,
            digits=digits,
            point=float(info.point),
            tick_size=tick_size,
            tick_value=tick_value,
            volume_min=float(info.volume_min),
            volume_max=float(info.volume_max),
            volume_step=float(info.volume_step),
            spread_points=int(info.spread),
            bid=float(tick.bid),
            ask=float(tick.ask),
        )

    def _ensure_valid_sl(
        self,
        symbol: str,
        side: OrderSide,
        price: float,
        sl: float,
        digits: int,
    ) -> float:
        info = mt5.symbol_info(symbol)  # type: ignore[attr-defined]
        if info is None:
            return round(float(sl), digits)

        point = float(info.point)
        stops_level_points = int(getattr(info, "trade_stops_level", 0) or 0)
        required_dist = max(stops_level_points * point + 2.0 * point, 10.0 * point)

        if side == OrderSide.BUY:
            return round(min(float(sl), price - required_dist), digits)
        return round(max(float(sl), price + required_dist), digits)

    def _candidate_filling_modes(self, symbol: str) -> list[int]:
        modes: list[int] = []
        info = mt5.symbol_info(symbol)  # type: ignore[attr-defined]
        if info is not None:
            filling_flags = int(getattr(info, "filling_mode", 0) or 0)
            if filling_flags & 2:
                modes.append(mt5.ORDER_FILLING_IOC)  # type: ignore[attr-defined]
            if filling_flags & 1:
                modes.append(mt5.ORDER_FILLING_FOK)  # type: ignore[attr-defined]

        for fallback in (
            mt5.ORDER_FILLING_IOC,  # type: ignore[attr-defined]
            mt5.ORDER_FILLING_FOK,  # type: ignore[attr-defined]
            mt5.ORDER_FILLING_RETURN,  # type: ignore[attr-defined]
        ):
            if fallback not in modes:
                modes.append(fallback)
        return modes

    def _order_submission_block_reason(self) -> Optional[str]:
        if self.login is None or self.server is None:
            return "MT5_LOGIN và MT5_SERVER phải được cấu hình để gửi lệnh."
        try:
            account = self.get_account_trading_info()
        except RuntimeError as error:
            return f"Không xác minh được tài khoản MT5: {error}"

        if account.login != self.login:
            return "MT5 login không khớp cấu hình."
        if account.server.casefold() != self.server.casefold():
            return "MT5 server không khớp cấu hình."
        if account.trade_mode == AccountTradeMode.DEMO:
            return None
        if account.trade_mode == AccountTradeMode.REAL and self.allow_live_trading:
            return None
        if account.trade_mode == AccountTradeMode.REAL:
            return "Tài khoản live bị chặn; cần bật ALLOW_LIVE_TRADING=true."
        return f"Loại tài khoản MT5 không được hỗ trợ ({account.trade_mode.value})."

    def send_market_order(
        self,
        intent: TradeIntent,
        lot: float,
        magic: int,
        deviation: int = 20,
        comment: str = "xau_trading",
        digits_override: Optional[int] = None,
    ) -> OrderExecutionResult:
        if not self.is_connected():
            return OrderExecutionResult(False, None, None, -1, "MT5 chưa kết nối")

        block_reason = self._order_submission_block_reason()
        if block_reason is not None:
            return OrderExecutionResult(False, None, None, -5, block_reason)

        spec = self.get_symbol_info(intent.symbol)
        digits = (
            int(digits_override)
            if digits_override is not None and digits_override >= 0
            else spec.digits
        )

        is_buy = intent.side == OrderSide.BUY
        order_type = mt5.ORDER_TYPE_BUY if is_buy else mt5.ORDER_TYPE_SELL  # type: ignore[attr-defined]
        price = round(float(spec.ask if is_buy else spec.bid), digits)
        safe_sl = self._ensure_valid_sl(
            symbol=intent.symbol,
            side=intent.side,
            price=price,
            sl=float(intent.stop_loss),
            digits=digits,
        )

        last_result = None
        for filling in self._candidate_filling_modes(intent.symbol):
            request: dict[str, object] = {
                "action": mt5.TRADE_ACTION_DEAL,  # type: ignore[attr-defined]
                "symbol": intent.symbol,
                "volume": float(lot),
                "type": order_type,
                "price": price,
                "sl": safe_sl,
                "deviation": int(deviation),
                "magic": int(magic),
                "comment": comment[:31],
                "type_time": mt5.ORDER_TIME_GTC,  # type: ignore[attr-defined]
                "type_filling": filling,
            }
            if intent.take_profit is not None:
                request["tp"] = round(float(intent.take_profit), digits)

            result = mt5.order_send(request)  # type: ignore[attr-defined]
            if result is None:
                return OrderExecutionResult(
                    False,
                    None,
                    None,
                    -2,
                    f"order_send trả về None: {mt5.last_error()}",  # type: ignore[attr-defined]
                )

            last_result = result
            if int(result.retcode) in {
                int(mt5.TRADE_RETCODE_DONE),  # type: ignore[attr-defined]
                int(mt5.TRADE_RETCODE_DONE_PARTIAL),  # type: ignore[attr-defined]
            }:
                return OrderExecutionResult(
                    success=True,
                    ticket=int(result.order) if result.order else None,
                    fill_price=float(result.price) if result.price else None,
                    retcode=int(result.retcode),
                    message=str(result.comment),
                )

            if int(result.retcode) != int(mt5.TRADE_RETCODE_INVALID_FILL):  # type: ignore[attr-defined]
                break

        assert last_result is not None
        return OrderExecutionResult(
            success=False,
            ticket=int(last_result.order) if last_result.order else None,
            fill_price=float(last_result.price) if last_result.price else None,
            retcode=int(last_result.retcode),
            message=str(last_result.comment),
        )

    def get_open_positions(
        self,
        symbol: Optional[str] = None,
        magic: Optional[int] = None,
    ) -> list[OpenPositionInfo]:
        if not self.is_connected():
            raise RuntimeError("MT5 chưa kết nối.")

        positions = mt5.positions_get(symbol=symbol) if symbol else mt5.positions_get()  # type: ignore[attr-defined]
        if positions is None:
            raise RuntimeError(
                f"Không thể lấy danh sách vị thế từ MT5: {mt5.last_error()}"  # type: ignore[attr-defined]
            )
        if len(positions) == 0:
            return []

        result: list[OpenPositionInfo] = []
        for pos in positions:
            pos_symbol = str(getattr(pos, "symbol", ""))
            pos_magic = int(getattr(pos, "magic", 0))
            if symbol and pos_symbol != symbol:
                continue
            if magic is not None and pos_magic != int(magic):
                continue

            pos_type = int(getattr(pos, "type", -1))
            if pos_type == int(mt5.POSITION_TYPE_BUY):  # type: ignore[attr-defined]
                side = OrderSide.BUY
            elif pos_type == int(mt5.POSITION_TYPE_SELL):  # type: ignore[attr-defined]
                side = OrderSide.SELL
            else:
                continue

            ticket = int(getattr(pos, "ticket", 0))
            result.append(
                OpenPositionInfo(
                    ticket=ticket,
                    position_id=int(getattr(pos, "identifier", 0) or ticket),
                    symbol=pos_symbol,
                    side=side,
                    volume=float(getattr(pos, "volume", 0.0)),
                    price_open=float(getattr(pos, "price_open", 0.0)),
                    sl=float(getattr(pos, "sl", 0.0)),
                    tp=float(getattr(pos, "tp", 0.0)),
                    magic=pos_magic,
                    comment=str(getattr(pos, "comment", "")),
                )
            )
        return result

    def _close_single_position(
        self,
        pos: object,
        deviation: int = 20,
        comment: str = "xau_close",
        digits_override: Optional[int] = None,
    ) -> PositionCloseResult:
        ticket = int(getattr(pos, "ticket", 0))
        symbol = str(getattr(pos, "symbol", ""))
        volume = float(getattr(pos, "volume", 0.0))
        pos_type = int(getattr(pos, "type", -1))

        spec = self.get_symbol_info(symbol)
        digits = (
            int(digits_override)
            if digits_override is not None and digits_override >= 0
            else spec.digits
        )

        if pos_type == int(mt5.POSITION_TYPE_BUY):  # type: ignore[attr-defined]
            close_type = mt5.ORDER_TYPE_SELL  # type: ignore[attr-defined]
            price = round(float(spec.bid), digits)
        elif pos_type == int(mt5.POSITION_TYPE_SELL):  # type: ignore[attr-defined]
            close_type = mt5.ORDER_TYPE_BUY  # type: ignore[attr-defined]
            price = round(float(spec.ask), digits)
        else:
            return PositionCloseResult(
                ticket=ticket,
                symbol=symbol,
                success=False,
                close_price=None,
                retcode=-3,
                message=f"Không hỗ trợ position type={pos_type}",
            )

        last_result = None
        for filling in self._candidate_filling_modes(symbol):
            request: dict[str, object] = {
                "action": mt5.TRADE_ACTION_DEAL,  # type: ignore[attr-defined]
                "symbol": symbol,
                "position": ticket,
                "volume": volume,
                "type": close_type,
                "price": price,
                "deviation": int(deviation),
                "comment": comment[:31],
                "type_time": mt5.ORDER_TIME_GTC,  # type: ignore[attr-defined]
                "type_filling": filling,
            }

            result = mt5.order_send(request)  # type: ignore[attr-defined]
            if result is None:
                return PositionCloseResult(
                    ticket=ticket,
                    symbol=symbol,
                    success=False,
                    close_price=None,
                    retcode=-2,
                    message=f"order_send trả về None khi đóng vị thế: {mt5.last_error()}",  # type: ignore[attr-defined]
                )

            last_result = result
            if int(result.retcode) == int(mt5.TRADE_RETCODE_DONE):  # type: ignore[attr-defined]
                return PositionCloseResult(
                    ticket=ticket,
                    symbol=symbol,
                    success=True,
                    close_price=float(result.price) if result.price else price,
                    retcode=int(result.retcode),
                    message=str(result.comment),
                )

            if int(result.retcode) != int(mt5.TRADE_RETCODE_INVALID_FILL):  # type: ignore[attr-defined]
                break

        assert last_result is not None
        return PositionCloseResult(
            ticket=ticket,
            symbol=symbol,
            success=False,
            close_price=float(last_result.price) if last_result.price else None,
            retcode=int(last_result.retcode),
            message=str(last_result.comment),
        )

    def close_position_by_ticket(
        self,
        ticket: int,
        deviation: int = 20,
        comment: str = "xau_close_ticket",
        digits_override: Optional[int] = None,
    ) -> PositionCloseResult:
        if not self.is_connected():
            return PositionCloseResult(
                ticket=int(ticket),
                symbol="",
                success=False,
                close_price=None,
                retcode=-1,
                message="MT5 chưa kết nối",
            )

        positions = mt5.positions_get(ticket=int(ticket))  # type: ignore[attr-defined]
        if positions is None:
            return PositionCloseResult(
                ticket=int(ticket),
                symbol="",
                success=False,
                close_price=None,
                retcode=-2,
                message=f"Không thể truy vấn vị thế từ MT5: {mt5.last_error()}",  # type: ignore[attr-defined]
            )
        if len(positions) == 0:
            return PositionCloseResult(
                ticket=int(ticket),
                symbol="",
                success=False,
                close_price=None,
                retcode=-4,
                message=f"Không tìm thấy vị thế mở với ticket={ticket}",
            )

        return self._close_single_position(
            pos=positions[0],
            deviation=deviation,
            comment=comment,
            digits_override=digits_override,
        )

    def close_positions_by_magic(
        self,
        magic: int,
        symbol: Optional[str] = None,
        deviation: int = 20,
        comment: str = "xau_close_magic",
        digits_override: Optional[int] = None,
    ) -> list[PositionCloseResult]:
        if not self.is_connected():
            raise RuntimeError("MT5 chưa kết nối.")

        positions = mt5.positions_get(symbol=symbol) if symbol else mt5.positions_get()  # type: ignore[attr-defined]
        if positions is None:
            raise RuntimeError(
                f"Không thể lấy danh sách vị thế từ MT5: {mt5.last_error()}"  # type: ignore[attr-defined]
            )
        if len(positions) == 0:
            return []

        results: list[PositionCloseResult] = []
        for pos in positions:
            if int(getattr(pos, "magic", 0)) != int(magic):
                continue
            if symbol and str(getattr(pos, "symbol", "")) != symbol:
                continue

            results.append(
                self._close_single_position(
                    pos=pos,
                    deviation=deviation,
                    comment=comment,
                    digits_override=digits_override,
                )
            )
        return results

    def get_closed_positions_by_magic(
        self,
        magic: int,
        from_utc: datetime,
        to_utc: Optional[datetime] = None,
        symbol: Optional[str] = None,
    ) -> list[ClosedPositionSummary]:
        if not self.is_connected():
            raise RuntimeError("MT5 chưa kết nối.")

        history_offset = self._history_time_offset()
        start_dt = ensure_utc(from_utc) + history_offset
        end_utc = (
            ensure_utc(to_utc)
            if to_utc is not None
            else ensure_utc(self.clock.now_utc())
        )
        end_dt = end_utc + history_offset

        deals = mt5.history_deals_get(start_dt, end_dt)  # type: ignore[attr-defined]
        if deals is None:
            last_error = mt5.last_error()  # type: ignore[attr-defined]
            raise RuntimeError(f"Không thể lấy lịch sử deal từ MT5: {last_error}")
        if len(deals) == 0:
            return []

        entry_in_types = {
            int(mt5.DEAL_ENTRY_IN),  # type: ignore[attr-defined]
            int(mt5.DEAL_ENTRY_INOUT),  # type: ignore[attr-defined]
        }
        exit_entries = {
            int(mt5.DEAL_ENTRY_OUT),  # type: ignore[attr-defined]
            int(mt5.DEAL_ENTRY_INOUT),  # type: ignore[attr-defined]
        }

        # Bước 1: Lưu magic của lệnh mở theo position_id
        position_magic: dict[int, int] = {}
        for d in deals:
            pos_id = int(getattr(d, "position_id", 0) or getattr(d, "ticket", 0))
            d_magic = int(getattr(d, "magic", 0))
            if int(getattr(d, "entry", -1)) in entry_in_types and d_magic != 0:
                position_magic[pos_id] = d_magic

        for deal in deals:
            if int(getattr(deal, "entry", -1)) not in exit_entries:
                continue
            pos_id = int(getattr(deal, "position_id", 0) or getattr(deal, "ticket", 0))
            if int(getattr(deal, "magic", 0)) != 0 or pos_id in position_magic:
                continue

            position_deals = mt5.history_deals_get(  # type: ignore[attr-defined]
                position=pos_id
            )
            if position_deals is None:
                last_error = mt5.last_error()  # type: ignore[attr-defined]
                raise RuntimeError(
                    f"Không thể xác minh magic cho position_id={pos_id}: {last_error}"
                )
            for position_deal in position_deals:
                position_magic_value = int(getattr(position_deal, "magic", 0))
                if (
                    int(getattr(position_deal, "entry", -1)) in entry_in_types
                    and position_magic_value != 0
                ):
                    position_magic[pos_id] = position_magic_value
                    break

        # Bước 2 & 3: Lọc deal đóng khớp magic (kể cả khi deal đóng bị ghi magic=0) và gom theo position_id
        grouped: dict[int, _GroupedPos] = {}
        for d in deals:
            if int(getattr(d, "entry", -1)) not in exit_entries:
                continue

            d_symbol = str(getattr(d, "symbol", ""))
            if symbol and d_symbol != symbol:
                continue

            pos_id = int(getattr(d, "position_id", 0) or getattr(d, "ticket", 0))
            d_magic = int(getattr(d, "magic", 0))
            effective_magic = d_magic if d_magic != 0 else position_magic.get(pos_id, 0)
            if effective_magic != int(magic):
                continue

            pnl = (
                float(getattr(d, "profit", 0.0) or 0.0)
                + float(getattr(d, "swap", 0.0) or 0.0)
                + float(getattr(d, "commission", 0.0) or 0.0)
            )
            time_msc = int(getattr(d, "time_msc", int(getattr(d, "time", 0)) * 1000))
            time_msc -= int(history_offset.total_seconds() * 1000)

            if pos_id not in grouped:
                grouped[pos_id] = _GroupedPos(
                    position_id=pos_id,
                    symbol=d_symbol,
                    magic=int(magic),
                    net_pnl=pnl,
                    close_time_msc=time_msc,
                )
            else:
                cur = grouped[pos_id]
                cur.net_pnl += pnl
                if time_msc > cur.close_time_msc:
                    cur.close_time_msc = time_msc

        summaries = [
            ClosedPositionSummary(
                position_id=item.position_id,
                symbol=item.symbol,
                magic=item.magic,
                net_pnl=round(item.net_pnl, 4),
                close_time_msc=item.close_time_msc,
            )
            for item in grouped.values()
        ]
        summaries.sort(key=lambda x: x.close_time_msc)
        return summaries

    def _history_time_offset(self) -> timedelta:
        if self.history_reference_symbol is None:
            return timedelta(0)

        first_tick = mt5.symbol_info_tick(self.history_reference_symbol)  # type: ignore[attr-defined]
        first_tick_time_msc = (
            int(getattr(first_tick, "time_msc", 0) or 0)
            if first_tick is not None
            else 0
        )
        if first_tick_time_msc <= 0:
            raise RuntimeError(
                f"Không xác định được giờ server MT5 từ tick '{self.history_reference_symbol}'."
            )

        max_polls = int(
            _REFERENCE_TICK_MAX_WAIT_SECONDS / _REFERENCE_TICK_POLL_SECONDS
        )
        tick_time_msc = first_tick_time_msc
        for _ in range(max_polls):
            time.sleep(_REFERENCE_TICK_POLL_SECONDS)
            second_tick = mt5.symbol_info_tick(  # type: ignore[attr-defined]
                self.history_reference_symbol
            )
            tick_time_msc = (
                int(getattr(second_tick, "time_msc", 0) or 0)
                if second_tick is not None
                else 0
            )
            if tick_time_msc > first_tick_time_msc:
                break
        else:
            raise RuntimeError(
                f"Tick tham chiếu '{self.history_reference_symbol}' không tiến triển "
                f"trong {_REFERENCE_TICK_MAX_WAIT_SECONDS:g} giây; "
                "không thể xác minh độ mới để đọc history."
            )

        now_msc = int(ensure_utc(self.clock.now_utc()).timestamp() * 1000)
        raw_offset_msc = tick_time_msc - now_msc
        offset_quantum_msc = 15 * 60 * 1000
        offset_msc = round(raw_offset_msc / offset_quantum_msc) * offset_quantum_msc
        max_offset_msc = 14 * 60 * 60 * 1000
        if abs(offset_msc) > max_offset_msc:
            raise RuntimeError("Độ lệch giờ server MT5 nằm ngoài phạm vi hợp lệ.")

        offset_alignment_error_msc = now_msc + offset_msc - tick_time_msc
        if abs(offset_alignment_error_msc) > 5 * 60 * 1000:
            raise RuntimeError(
                f"Không xác định được độ lệch giờ server đáng tin cậy từ tick '{self.history_reference_symbol}'."
            )
        return timedelta(milliseconds=offset_msc)