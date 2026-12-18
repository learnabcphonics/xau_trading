from unittest.mock import Mock

import pytest

from src.application import trading
from src.execution import OrderSide


def test_run_application_closes_container_when_use_case_fails(monkeypatch):
    container = Mock()
    run_once = Mock(side_effect=RuntimeError("trade cycle failed"))
    monkeypatch.setattr(trading, "run_once", run_once)

    with pytest.raises(RuntimeError, match="trade cycle failed"):
        trading.run_application(
            container=container,
            poll_seconds=0,
            max_cycles=1,
            dry_run=True,
            side=OrderSide.BUY,
            sl_price_distance=2.0,
            tp_price_distance=4.0,
            sync_only=False,
        )

    container.close.assert_called_once_with()
