from __future__ import annotations

from dataclasses import MISSING, dataclass, fields
from typing import Any, Mapping, Optional, get_type_hints

from .converters import coerce_value


@dataclass(frozen=True)
class AppSettings:
    mt5_login: Optional[int]
    mt5_password: Optional[str]
    mt5_server: Optional[str]
    mt5_path: Optional[str]
    symbol: str

    price_digits: Optional[int] = None
    magic_number: int = 202612
    state_file: str = "runtime_state.json"
    risk_state_db: str = "risk_state.sqlite3"
    allow_live_trading: bool = False

    @classmethod
    def from_mapping(cls, values: Mapping[str, Any]) -> "AppSettings":
        hints = get_type_hints(cls)
        settings: dict[str, Any] = {}
        required = {"mt5_login", "mt5_password", "mt5_server", "mt5_path", "symbol"}
        for field in fields(cls):
            if field.name in values:
                raw_value = values[field.name]
            elif field.default is not MISSING:
                raw_value = field.default
            elif field.default_factory is not MISSING:
                raw_value = field.default_factory()
            elif field.name in required:
                raw_value = None
            else:
                raise ValueError(f"Thiếu cấu hình bắt buộc: {field.name}.")
            if field.name == "symbol" and (raw_value is None or raw_value == ""):
                raise ValueError("SYMBOL phải được cấu hình.")
            settings[field.name] = coerce_value(field.name, raw_value, hints[field.name])

        result = cls(**settings)
        result.validate()
        return result

    def validate(self) -> None:
        if not self.symbol.strip():
            raise ValueError("SYMBOL phải được cấu hình.")
        if self.mt5_login is not None and self.mt5_login <= 0:
            raise ValueError("mt5_login phải lớn hơn 0.")
        if self.price_digits is not None and self.price_digits < 0:
            raise ValueError("price_digits không được âm.")
        if self.magic_number < 0:
            raise ValueError("magic_number không được âm.")
