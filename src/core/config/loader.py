from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from .exceptions import ConfigLoadError


class ConfigLoader:
    """Read YAML configuration files without applying source precedence."""

    def load_yaml(self, path: str | Path) -> dict[str, Any]:
        config_path = Path(path)
        if not config_path.exists():
            return {}

        try:
            with config_path.open("r", encoding="utf-8") as config_file:
                document = yaml.safe_load(config_file)
        except (OSError, yaml.YAMLError) as error:
            raise ConfigLoadError(
                f"Không thể đọc cấu hình YAML {config_path}: {error}"
            ) from error

        if document is None:
            return {}
        if not isinstance(document, Mapping):
            raise ConfigLoadError(f"Cấu hình YAML {config_path} phải là một object.")
        return dict(document)
