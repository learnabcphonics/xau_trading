from __future__ import annotations

from src.core.logging import setup_logger


def test_setup_logger_writes_to_file_and_replaces_handlers(tmp_path):
    logger = setup_logger(tmp_path)
    first_handlers = logger.handlers[:]

    logger.info("first setup")
    for handler in logger.handlers:
        handler.flush()

    log_path = tmp_path / "mvp_execution.log"
    assert "first setup" in log_path.read_text(encoding="utf-8")

    same_logger = setup_logger(tmp_path)
    assert same_logger is logger
    assert len(same_logger.handlers) == 2
    assert all(handler not in same_logger.handlers for handler in first_handlers)

    same_logger.info("second setup")
    for handler in same_logger.handlers:
        handler.flush()

    assert "second setup" in log_path.read_text(encoding="utf-8")
