"""Tests for :mod:`pixstar_uploader.logging_setup`."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from pixstar_uploader.config import LoggingConfig
from pixstar_uploader.logging_setup import configure_logging


def test_file_logging_uses_rotation(tmp_path: Path) -> None:
    log_file = tmp_path / "logs" / "pixstar-uploader.log"
    config = LoggingConfig(
        level="INFO",
        file=log_file,
        max_bytes=128,
        backup_count=2,
    )

    configure_logging(config)

    handlers = logging.getLogger().handlers
    rotating = [
        handler for handler in handlers if isinstance(handler, RotatingFileHandler)
    ]
    assert len(rotating) == 1
    assert rotating[0].maxBytes == 128
    assert rotating[0].backupCount == 2
    assert log_file.parent.is_dir()
