from __future__ import annotations

import logging
from pathlib import Path
import time
from typing import Optional

from config.settings import AppSettings
from connectors.base import OrderSide, SymbolInfo, TradeIntent
from connectors.mt5_connector import MT5Connector
from risk.guard import RiskGuard
from risk.persistence import RiskPersistence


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


def run_once(
    settings: AppSettings,
    connector: MT5Connector,
    guard: RiskGuard,
    persistence: RiskPersistence,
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

    logger.info(
        f"[LIVE-DEMO] Đang gửi lệnh thật: symbol={intent.symbol} side={intent.side.value} "
        f"lot={decision.lot:.2f} sl={sl_str} tp={tp_str} magic={settings.magic_number}"
    )
    persistence.record_execution_event(
        decision.decision_id,
        "dispatch_started",
        message="Bắt đầu gửi lệnh tới MT5.",
    )
    result = connector.send_market_order(
        intent=intent,
        lot=decision.lot,
        magic=settings.magic_number,
        deviation=20,
        comment="xau_demo_test",
        digits_override=active_digits,
    )
    logger.info("OrderExecutionResult: %s", result)
    persistence.record_execution_event(
        decision.decision_id,
        "accepted" if result.success else "rejected",
        ticket=result.ticket,
        retcode=result.retcode,
        fill_price=result.fill_price,
        message=result.message,
    )


def main(
    poll_seconds: int = 5,
    max_cycles: int = 1,
    dry_run: bool = True,
    side: OrderSide = OrderSide.BUY,
    sl_price_distance: float = 2.0,
    tp_price_distance: Optional[float] = 4.0,
) -> None:
    logger = setup_logger("logs")
    settings = AppSettings.from_env()

    connector = MT5Connector(
        login=settings.mt5_login,
        password=settings.mt5_password,
        server=settings.mt5_server,
        path=settings.mt5_path,
    )
    logger.info("Khởi động xau_trading (dry_run=%s, max_cycles=%d)", dry_run, max_cycles)
    if not connector.connect():
        logger.error("Không thể kết nối tới MetaTrader 5.")
        return

    account_key = f"{settings.mt5_server or 'unknown'}:{settings.mt5_login or 'unknown'}"
    persistence = RiskPersistence(settings.risk_state_db)
    try:
        persistence.import_legacy_account_state(
            state_path=settings.state_file,
            account_key=account_key,
            magic=settings.magic_number,
        )
        guard = RiskGuard(
            config=settings.to_risk_config(),
            persistence=persistence,
            account_key=account_key,
            magic=settings.magic_number,
            margin_calculator=connector.calculate_required_margin,
        )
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