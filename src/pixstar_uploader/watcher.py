"""Filesystem watching via inotify (watchdog).

The watcher only *notifies* about candidate paths; all filtering and uploading
happens in the service. New/changed/moved files refresh a path's timestamp so
the service can wait for a quiet "settle" period before uploading -- this is
what prevents half-copied large files from being sent.

inotify is reliable on a local filesystem (e.g. an ext4/btrfs mdadm RAID-1 over
USB); it is only unreliable on *network* mounts (NFS/CIFS). The service still
runs a periodic safety scan to catch anything events miss (service downtime,
remounts, bulk copies).
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Protocol

from watchdog.events import (
    FileCreatedEvent,
    FileModifiedEvent,
    FileMovedEvent,
    FileSystemEvent,
    FileSystemEventHandler,
)
from watchdog.observers import Observer

#: Called with the path of a file that was just created/modified/moved.
EventCallback = Callable[[Path], None]


class Watcher(Protocol):
    """A startable/stoppable source of file events."""

    def start(self) -> None: ...

    def stop(self) -> None: ...


class WatchdogWatcher:
    """Watches the given roots recursively and reports file paths."""

    def __init__(
        self,
        roots: Iterable[str | os.PathLike[str]],
        callback: EventCallback,
    ) -> None:
        self._observer = Observer()
        handler = _Handler(callback)
        for root in roots:
            self._observer.schedule(handler, str(root), recursive=True)

    def start(self) -> None:
        self._observer.start()

    def stop(self) -> None:
        self._observer.stop()
        self._observer.join(timeout=5)


class _Handler(FileSystemEventHandler):
    def __init__(self, callback: EventCallback) -> None:
        self._callback = callback

    def on_created(self, event: FileCreatedEvent) -> None:
        self._notify_file(event)

    def on_modified(self, event: FileModifiedEvent) -> None:
        self._notify_file(event)

    def on_moved(self, event: FileMovedEvent) -> None:
        self._callback(Path(os.fsdecode(event.dest_path)))

    def on_deleted(self, event: FileSystemEvent) -> None:
        self._callback(Path(os.fsdecode(event.src_path)))

    def _notify_file(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._callback(Path(os.fsdecode(event.src_path)))
