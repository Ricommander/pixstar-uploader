"""Integration test for the real watchdog-based watcher."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from pixstar_uploader.watcher import WatchdogWatcher


def test_watchdog_reports_created_file(tmp_path: Path) -> None:
    seen: list[Path] = []
    lock = threading.Lock()

    def callback(path: Path) -> None:
        with lock:
            seen.append(path)

    watcher = WatchdogWatcher([tmp_path], callback)
    watcher.start()
    try:
        # Give the OS watch a moment to register before creating the file.
        time.sleep(0.3)
        (tmp_path / "new.jpg").write_bytes(b"data")

        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with lock:
                if any(p.name == "new.jpg" for p in seen):
                    break
            time.sleep(0.05)
    finally:
        watcher.stop()

    with lock:
        assert any(p.name == "new.jpg" for p in seen)
