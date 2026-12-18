from __future__ import annotations

import logging
from pathlib import Path
import time
from typing import Optional

from dotenv import load_dotenv

from src.core.adapters.base import (
    AccountTradingInfo,
    AccountTradeMode,
    OrderSide,
    SymbolInfo,
    TradeIntent,
)
from src.core.config.manager import ConfigManager
from src.core.config.settings import AppSettings
from src.core.adapters.mt5_connector import MT5Connector
from src.risk.guard import RiskGuard
from src.risk.repositories import RiskRepository


def setup_logger(log_dir: str = "logs") -> logging.Logger:
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("xau_trading.mvp")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)

    file_handler = logging.FileHandler(Path(log_dir) / "mvp_execution.log", encoding="utf-8")
    file_handler.setFormatter(formatter)

    logger.addHandler(stream_handler)
    logger.addHandler(file_handler)
    return logger


def resolve_digits(settings: AppSettings, spec: SymbolInfo) -> int:
    if settings.price_digits is not None and settings.price_digits >= 0:
        return int(settings.price_digits)
    return int(spec.digits)


def build_test_intent(
    symbol: str,
    side: OrderSide,
    entry_price: float,
    digits: int,
    sl_price_distance: float = 2.0,
    tp_price_distance: Optional[float] = 4.0,
) -> TradeIntent:
    if side == OrderSide.BUY:
        stop_loss = entry_price - sl_price_distance
        take_profit = (entry_price + tp_price_distance) if tp_price_distance is not None else None
    else:
        stop_loss = entry_price + sl_price_distance
        take_profit = (entry_price - tp_price_distance) if tp_price_distance is not None else None

    return TradeIntent(
        symbol=symbol,
        side=side,
        entry_price=round(entry_price, digits),
        stop_loss=round(stop_loss, digits),
        take_profit=round(take_profit, digits) if take_profit is not None else None,
        strategy_name="demo_live_test",
    )


def _account_order_block_reason(
    settings: AppSettings,
    connector: MT5Connector,
    account_info: Optional[AccountTradingInfo] = None,
) -> Optional[str]:
    if settings.mt5_login is None or settings.mt5_server is None:
        return "MT5_LOGIN và MT5_SERVER phải được cấu hình để xác minh tài khoản trước khi gửi lệnh."

    if account_info is None:
        try:
            account_info = connector.get_account_trading_info()
        except RuntimeError as error:
            return f"Không xác minh được tài khoản MT5; chặn gửi lệnh: {error}"

    if account_info.login != settings.mt5_login:
        return "MT5 login không khớp cấu hình; chặn gửi lệnh."
    if account_info.server.casefold() != settings.mt5_server.casefold():
        return "MT5 server không khớp cấu hình; chặn gửi lệnh."
    if account_info.trade_mode == AccountTradeMode.DEMO:
        return None
    if account_info.trade_mode == AccountTradeMode.REAL and settings.allow_live_trading:
        return None
    if account_info.trade_mode == AccountTradeMode.REAL:
        return "Tài khoản live bị chặn; cần bật ALLOW_LIVE_TRADING=true để cho phép."
    return (
        f"Loại tài khoản MT5 không được hỗ trợ ({account_info.trade_mode.value}); "
        "chặn gửi lệnh."
    )


def run_once(
    settings: AppSettings,
    connector: MT5Connector,
    guard: RiskGuard,
    persistence: RiskRepository,
    logger: logging.Logger,
    dry_run: bool = True,
    side: OrderSide = OrderSide.BUY,
    sl_price_distance: float = 2.0,
    tp_price_distance: Optional[float] = 4.0,
) -> None:
    balance, equity = connector.get_account_metrics()

    spec = connector.get_symbol_info(settings.symbol)
    active_digits = resolve_digits(settings, spec)
    price_fmt = f"{{:.{active_digits}f}}"

    entry_price = spec.ask if side == OrderSide.BUY else spec.bid
    intent = build_test_intent(
        symbol=settings.symbol,
        side=side,
        entry_price=entry_price,
        digits=active_digits,
        sl_price_distance=sl_price_distance,
        tp_price_distance=tp_price_distance,
    )

    snapshot = guard.build_snapshot(
        connector=connector,
        magic=settings.magic_number,
        symbol=settings.symbol,
        expect_closed_positions=guard.config.block_when_history_unsynced,
        symbol_info_resolver=connector.get_symbol_info,
    )
    decision = guard.evaluate_trade(
        intent=intent,
        symbol_info=spec,
        snapshot=snapshot,
    )
    if decision.decision_id is None:
        raise RuntimeError("Risk decision was not persisted; refusing to continue.")

    logger.info(
        f"Balance={balance:.2f} | Equity={equity:.2f} | "
        f"ConsecLosses={snapshot.consecutive_losses} | "
        f"Symbol={spec.symbol} | Digits={active_digits} (broker={spec.digits}) | Spread={spec.spread_points} | "
        f"Bid={price_fmt.format(spec.bid)} | Ask={price_fmt.format(spec.ask)} | "
        f"UTC={snapshot.evaluated_at_utc.strftime('%Y-%m-%d')}"
    )
    logger.info(
        "RiskDecision id=%s allowed=%s lot=%.2f reason=%s",
        decision.decision_id,
        decision.allowed,
        decision.lot,
        decision.reason,
    )

    if not decision.allowed:
        logger.warning("Lệnh bị chặn bởi RiskGuard: %s", decision.reason)
        return

    sl_str = price_fmt.format(intent.stop_loss)
    tp_str = price_fmt.format(intent.take_profit) if intent.take_profit is not None else "None"

    if dry_run:
        logger.info(
            f"[DRY-RUN] Không gửi lệnh thật: side={intent.side.value} lot={decision.lot:.2f} "
            f"entry={price_fmt.format(intent.entry_price)} sl={sl_str} tp={tp_str}"
        )
        persistence.record_execution_event(
            decision.decision_id,
            "dry_run",
            message="Lệnh được RiskGuard cho phép nhưng không gửi do dry_run.",
        )
        return

    account_block_reason = _account_order_block_reason(settings, connector)
    if account_block_reason is not None:
        logger.error("%s", account_block_reason)
        persistence.record_execution_event(
            decision.decision_id,
            "account_guard_blocked",
            message=account_block_reason,
        )
        return

    account_key = f"{settings.mt5_server}:{settings.mt5_login}"
    if not persistence.start_order_submission_if_clear(
        account_key,
        settings.magic_number,
        intent.symbol,
        decision.decision_id,
        "Bắt đầu gửi lệnh tới MT5.",
    ):
        reason = "Có lần gửi lệnh trước chưa xác minh kết quả; chặn gửi lặp để cần đối soát."
        logger.error("%s", reason)
        persistence.record_execution_event(
            decision.decision_id,
            "duplicate_guard_blocked",
            message=reason,
        )
        return

    logger.info(
        f"[ORDER-SUBMISSION] Đang gửi lệnh: symbol={intent.symbol} side={intent.side.value} "
        f"lot={decision.lot:.2f} sl={sl_str} tp={tp_str} magic={settings.magic_number}"
    )
    result = connector.send_market_order(
        intent=intent,
        lot=decision.lot,
        magic=settings.magic_number,
        deviation=20,
        comment="xau_demo_test",
        digits_override=active_digits,
    )
    if not result.success:
        status = "execution_unknown" if result.retcode == -2 else "rejected"
        persistence.record_execution_event(
            decision.decision_id,
            status,
            ticket=result.ticket,
            retcode=result.retcode,
            fill_price=result.fill_price,
            message=result.message,
        )
        logger.info("OrderExecutionResult: %s", result)
        return

    persistence.record_execution_event(
        decision.decision_id,
        "broker_accepted",
        ticket=result.ticket,
        retcode=result.retcode,
        fill_price=result.fill_price,
        message=result.message,
    )
    try:
        open_positions = connector.get_open_positions(
            symbol=intent.symbol,
            magic=settings.magic_number,
        )
    except RuntimeError as error:
        reason = f"Broker đã chấp nhận nhưng không xác minh được vị thế; chặn gửi lặp: {error}"
        persistence.record_execution_event(
            decision.decision_id,
            "execution_unknown",
            ticket=result.ticket,
            retcode=result.retcode,
            fill_price=result.fill_price,
            message=reason,
        )
        logger.error("%s", reason)
        return

    if len(open_positions) <= snapshot.symbol_open_positions_count:
        reason = "Broker đã chấp nhận nhưng chưa xác nhận vị thế mới; chặn gửi lặp để cần đối soát."
        persistence.record_execution_event(
            decision.decision_id,
            "execution_unknown",
            ticket=result.ticket,
            retcode=result.retcode,
            fill_price=result.fill_price,
            message=reason,
        )
        logger.error("%s", reason)
        return

    persistence.record_execution_event(
        decision.decision_id,
        "position_confirmed",
        ticket=result.ticket,
        retcode=result.retcode,
        fill_price=result.fill_price,
        message=result.message,
    )
    logger.info("OrderExecutionResult: %s", result)


def run_sync_only(
    settings: AppSettings,
    connector: MT5Connector,
    guard: RiskGuard,
    logger: logging.Logger,
    poll_seconds: float = 15.0,
    max_cycles: Optional[int] = 1,
) -> None:
    if poll_seconds < 0:
        raise ValueError("poll_seconds không được âm.")
    if max_cycles is not None and max_cycles < 1:
        raise ValueError("max_cycles phải lớn hơn 0 hoặc là None.")
    if max_cycles is None and poll_seconds == 0:
        raise ValueError("poll_seconds phải lớn hơn 0 khi chạy sync-only liên tục.")

    cycle = 0
    while max_cycles is None or cycle < max_cycles:
        cycle += 1
        if settings.mt5_login is None or settings.mt5_server is None:
            raise RuntimeError(
                "Sync-only cần MT5_LOGIN và MT5_SERVER để xác minh đúng tài khoản."
            )

        try:
            account_info = connector.get_account_trading_info()
        except RuntimeError as error:
            logger.warning(
                "SYNC-ONLY cycle=%d account verification failed; retrying next cycle: %s",
                cycle,
                error,
            )
        else:
            account_block_reason = _account_order_block_reason(
                settings,
                connector,
                account_info=account_info,
            )
            if account_block_reason is not None:
                raise RuntimeError(
                    f"Sync-only dừng vì không xác minh được tài khoản: {account_block_reason}"
                )

            try:
                snapshot = guard.build_snapshot(
                    connector=connector,
                    magic=settings.magic_number,
                    symbol=settings.symbol,
                    expect_closed_positions=guard.config.block_when_history_unsynced,
                    symbol_info_resolver=connector.get_symbol_info,
                )
            except RuntimeError as error:
                logger.warning(
                    "SYNC-ONLY cycle=%d sync failed; retrying next cycle: %s",
                    cycle,
                    error,
                )
            else:
                if snapshot.history_synced:
                    logger.info(
                        "SYNC-ONLY cycle=%d history_synced=true closed=%d realized_pnl=%.2f "
                        "consecutive_losses=%d",
                        cycle,
                        snapshot.closed_positions_count,
                        snapshot.realized_pnl,
                        snapshot.consecutive_losses,
                    )
                else:
                    logger.warning(
                        "SYNC-ONLY cycle=%d history_synced=false; watermark được giữ nguyên. %s",
                        cycle,
                        snapshot.note or "",
                    )

        if max_cycles is None or cycle < max_cycles:
            time.sleep(poll_seconds)


def main(
    poll_seconds: int = 5,
    max_cycles: Optional[int] = 1,
    dry_run: bool = True,
    side: OrderSide = OrderSide.BUY,
    sl_price_distance: float = 2.0,
    tp_price_distance: Optional[float] = 4.0,
    sync_only: bool = False,
) -> None:
    if max_cycles is not None and max_cycles < 1:
        raise ValueError("max_cycles phải lớn hơn 0 hoặc là None.")
    if max_cycles is None and not sync_only:
        raise ValueError("max_cycles=None chỉ được dùng với sync_only=True.")

    load_dotenv()
    logger = setup_logger("logs")
    application_config = ConfigManager().load()
    settings = application_config.app_settings
    risk_config = application_config.risk_config

    connector = MT5Connector(
        login=settings.mt5_login,
        password=settings.mt5_password,
        server=settings.mt5_server,
        path=settings.mt5_path,
        allow_live_trading=settings.allow_live_trading,
        history_reference_symbol=settings.symbol,
    )
    logger.info(
        "Khởi động xau_trading (sync_only=%s, dry_run=%s, max_cycles=%s)",
        sync_only,
        dry_run,
        max_cycles if max_cycles is not None else "unbounded",
    )
    if not connector.connect():
        logger.error("Không thể kết nối tới MetaTrader 5.")
        return

    account_key = f"{settings.mt5_server or 'unknown'}:{settings.mt5_login or 'unknown'}"
    persistence = RiskRepository(settings.risk_state_db)
    try:
        persistence.import_legacy_account_state(
            state_path=settings.state_file,
            account_key=account_key,
            magic=settings.magic_number,
        )
        guard = RiskGuard(
            config=risk_config,
            persistence=persistence,
            account_key=account_key,
            magic=settings.magic_number,
            margin_calculator=connector.calculate_required_margin,
        )
        if sync_only:
            logger.info("SYNC-ONLY: chỉ đồng bộ history/risk state; không gửi lệnh.")
            run_sync_only(
                settings=settings,
                connector=connector,
                guard=guard,
                logger=logger,
                poll_seconds=poll_seconds,
                max_cycles=max_cycles,
            )
        elif max_cycles is not None:
            for cycle in range(1, max_cycles + 1):
                logger.info("--- Bắt đầu chu kỳ %d/%d ---", cycle, max_cycles)
                run_once(
                    settings=settings,
                    connector=connector,
                    guard=guard,
                    persistence=persistence,
                    logger=logger,
                    dry_run=dry_run,
                    side=side,
                    sl_price_distance=sl_price_distance,
                    tp_price_distance=tp_price_distance,
                )
                if cycle < max_cycles:
                    time.sleep(poll_seconds)
    finally:
        try:
            connector.shutdown()
        finally:
            persistence.close()
            logger.info("Đã ngắt kết nối MT5.")


if __name__ == "__main__":
    main(
        poll_seconds=5,
        max_cycles=1,
        dry_run=True,
        side=OrderSide.BUY,
        sl_price_distance=2.0,
        tp_price_distance=4.0,
    )