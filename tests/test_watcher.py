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


def _start_watcher(
    tmp_path: Path,
) -> tuple[WatchdogWatcher, list[Path], threading.Lock]:
    seen: list[Path] = []
    lock = threading.Lock()

    def callback(path: Path) -> None:
        with lock:
            seen.append(path)

    watcher = WatchdogWatcher([tmp_path], callback)
    watcher.start()
    time.sleep(0.3)
    return watcher, seen, lock


def _wait_for_path(
    path: Path, seen: list[Path], lock: threading.Lock, *, timeout: float = 10
) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with lock:
            if path in seen:
                return True
        time.sleep(0.05)
    return False


def test_watchdog_reports_deleted_file_for_mirror_rescan(tmp_path: Path) -> None:
    deleted = tmp_path / "album.jpg"
    deleted.write_bytes(b"data")
    watcher, seen, lock = _start_watcher(tmp_path)
    try:
        deleted.unlink()
        assert _wait_for_path(deleted, seen, lock)
    finally:
        watcher.stop()


def test_watchdog_reports_moved_directory_for_mirror_rescan(tmp_path: Path) -> None:
    source = tmp_path / "before"
    destination = tmp_path / "after"
    source.mkdir()
    watcher, seen, lock = _start_watcher(tmp_path)
    try:
        source.rename(destination)
        assert _wait_for_path(destination, seen, lock)
    finally:
        watcher.stop()
