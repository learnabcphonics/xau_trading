from __future__ import annotations

from typing import Any, Optional

import MetaTrader5 as mt5  # type: ignore[import-not-found]


class MT5Session:
    def __init__(
        self,
        login: Optional[int] = None,
        password: Optional[str] = None,
        server: Optional[str] = None,
        path: Optional[str] = None,
    ) -> None:
        self.login = login
        self.password = password
        self.server = server
        self.path = path
        self._connected = False

    @property
    def api(self) -> Any:
        return mt5

    def connect(self) -> bool:
        if self.is_connected():
            return True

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
        try:
            mt5.shutdown()  # type: ignore[attr-defined]
        finally:
            self._connected = False

    def is_connected(self) -> bool:
        if not self._connected:
            return False
        return mt5.terminal_info() is not None  # type: ignore[attr-defined]
