from __future__ import annotations

from typing import Optional

from src.application import run_application
from src.bootstrap import build_container
from src.execution import OrderSide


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

    run_application(
        container=build_container(log_dir="logs"),
        poll_seconds=poll_seconds,
        max_cycles=max_cycles,
        dry_run=dry_run,
        side=side,
        sl_price_distance=sl_price_distance,
        tp_price_distance=tp_price_distance,
        sync_only=sync_only,
    )


if __name__ == "__main__":
    main(
        poll_seconds=5,
        max_cycles=1,
        dry_run=True,
        side=OrderSide.BUY,
        sl_price_distance=2.0,
        tp_price_distance=4.0,
    )
