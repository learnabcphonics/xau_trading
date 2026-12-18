from datetime import datetime, timezone

import pytest

from src.application.market_data_sync import build_parser


def test_sync_cli_parses_date_only_as_utc():
    args = build_parser().parse_args(["--from-utc", "2024-01-01"])

    assert args.from_utc == datetime(2024, 1, 1, tzinfo=timezone.utc)


def test_sync_cli_normalizes_offset_datetime_to_utc():
    args = build_parser().parse_args(
        ["--from-utc", "2024-01-01T07:00:00+07:00"]
    )

    assert args.from_utc == datetime(2024, 1, 1, tzinfo=timezone.utc)


def test_sync_cli_rejects_timezone_naive_datetime():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--from-utc", "2024-01-01T07:00:00"])
