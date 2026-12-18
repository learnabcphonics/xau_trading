from __future__ import annotations

from dataclasses import MISSING, dataclass, fields
import math
from typing import Any, Mapping, Optional, Union, get_args, get_origin, get_type_hints

from dotenv import load_dotenv

load_dotenv()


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
    def from_env(cls) -> "AppSettings":
        from .manager import ConfigManager

        return ConfigManager().load().app_settings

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
            settings[field.name] = _coerce_value(
                field.name, raw_value, hints[field.name]
            )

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


def _coerce_value(name: str, value: Any, expected_type: Any) -> Any:
    choices = get_args(expected_type)
    if choices and type(None) in choices:
        if value is None or value == "":
            return None
        expected_type = next(choice for choice in choices if choice is not type(None))

    try:
        if expected_type is bool:
            if isinstance(value, bool):
                return value
            if isinstance(value, str):
                normalized = value.strip().lower()
                if normalized in {"1", "true", "yes", "on"}:
                    return True
                if normalized in {"0", "false", "no", "off"}:
                    return False
            raise ValueError("expected a boolean")
        if expected_type is int:
            if isinstance(value, bool):
                raise ValueError("boolean is not an integer setting")
            return int(value)
        if expected_type is float:
            if isinstance(value, bool):
                raise ValueError("boolean is not a numeric setting")
            parsed = float(value)
            if not math.isfinite(parsed):
                raise ValueError("number must be finite")
            return parsed
        if expected_type is str:
            if not isinstance(value, str):
                raise ValueError("expected a string")
            return value.strip()
    except (TypeError, ValueError) as error:
        raise ValueError(f"Cấu hình {name} không hợp lệ: {value!r} ({error}).") from error

    origin = get_origin(expected_type)
    if origin is Union:
        for option in get_args(expected_type):
            try:
                return _coerce_value(name, value, option)
            except ValueError:
                continue
    return value
