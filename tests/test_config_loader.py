from __future__ import annotations

import pytest

from src.core.config.exceptions import ConfigLoadError
from src.core.config.loader import ConfigLoader


def test_loader_returns_raw_yaml_mapping(tmp_path):
    config_path = tmp_path / "nested.yaml"
    config_path.write_text(
        "risk:\n  max_daily_loss_pct: 2\nunknown_option: true\n",
        encoding="utf-8",
    )

    assert ConfigLoader().load_yaml(config_path) == {
        "risk": {"max_daily_loss_pct": 2},
        "unknown_option": True,
    }


def test_loader_returns_empty_mapping_for_missing_or_empty_file(tmp_path):
    loader = ConfigLoader()

    assert loader.load_yaml(tmp_path / "missing.yaml") == {}

    empty_path = tmp_path / "empty.yaml"
    empty_path.write_text("", encoding="utf-8")
    assert loader.load_yaml(empty_path) == {}


def test_loader_reports_invalid_yaml(tmp_path):
    config_path = tmp_path / "invalid.yaml"
    config_path.write_text("risk: [invalid", encoding="utf-8")

    with pytest.raises(ConfigLoadError, match="Không thể đọc cấu hình YAML"):
        ConfigLoader().load_yaml(config_path)


def test_loader_rejects_non_mapping_yaml(tmp_path):
    config_path = tmp_path / "list.yaml"
    config_path.write_text("- item\n", encoding="utf-8")

    with pytest.raises(ConfigLoadError, match="phải là một object"):
        ConfigLoader().load_yaml(config_path)
