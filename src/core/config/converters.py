from __future__ import annotations

import math
from typing import Any, Union, get_args, get_origin


def coerce_value(name: str, value: Any, expected_type: Any) -> Any:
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
                return coerce_value(name, value, option)
            except ValueError:
                continue
    return value
