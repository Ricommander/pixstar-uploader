"""The long-running uploader service.

:class:`Service` ties everything together: it logs in, optionally resets the
frame, performs an initial catch-up scan, then reacts to filesystem events while
also running a periodic safety scan. The pure orchestration steps
(:meth:`run_once`, :meth:`process_paths`, :meth:`delete_all_albums`) are kept
free of threading so they can be unit-tested directly.
"""

from __future__ import annotations

import logging
import signal
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from .config import Config
from .ignore import IgnoreMatcher
from .models import AlbumBatch
from .naming import album_name_for_folder
from .pixstar import PixstarClient, PixstarError
from .scanner import ScanError, ScanOptions, find_root, is_eligible_file, scan_roots
from .state import ManifestStore
from .uploader import Uploader, UploadResult, UploadSummary
from .watcher import WatchdogWatcher, Watcher

logger = logging.getLogger(__name__)

WatcherFactory = Callable[[Iterable[Path], Callable[[Path], None]], Watcher]

_TICK_SECONDS = 1.0


class Service:
    """Coordinates scanning, watching and uploading for the daemon."""

    def __init__(
        self,
        config: Config,
        client: PixstarClient,
        *,
        watcher_factory: WatcherFactory | None = None,
    ) -> None:
        self._config = config
        self._client = client
        self._state = ManifestStore(config.state_dir)
        self._uploader = Uploader(
            client, self._state, album_image_limit=config.input.album_image_limit
        )
        self._options = ScanOptions(
            extensions=config.input.extensions,
            min_file_size_kb=config.input.min_file_size_kb,
            root_album_name=config.input.root_album_name,
        )
        self._watcher_factory = watcher_factory or WatchdogWatcher
        self._stop = threading.Event()
        self._pending: dict[Path, float] = {}
        self._pending_lock = threading.Lock()

    # --- orchestration (no threading) --------------------------------------

    def login(self) -> None:
        """Authenticate the underlying Pix-Star client."""

        self._client.login(self._config.pixstar.username, self._config.pixstar.password)

    def run_once(self, *, respect_stop: bool = True) -> UploadSummary:
        """Perform one full scan of all roots and upload everything new."""

        scan_started = time.monotonic()
        logger.info(
            "full scan started: mode=%s roots=%d",
            self._config.sync.mode,
            len(self._config.input.roots),
        )
        if self._config.sync.mode == "mirror":
            missing_roots = [
                root for root in self._config.input.roots if not root.is_dir()
            ]
            if missing_roots:
                logger.error(
                    "mirror sync skipped because input roots are unavailable: %s",
                    ", ".join(str(root) for root in missing_roots),
                )
                summary = UploadSummary(
                    results=[
                        UploadResult(album_name=str(root), failed=1)
                        for root in missing_roots
                    ]
                )
                logger.error(
                    "full scan aborted: unavailable_roots=%d failed=%d duration_seconds=%.1f",
                    len(missing_roots),
                    summary.failed,
                    time.monotonic() - scan_started,
                )
                return summary

        try:
            batches = scan_roots(
                self._config.input.roots, self._options, ignore_for=self._ignore_for
            )
        except ScanError as exc:
            logger.error(
                "full scan aborted; remote reconciliation was not attempted: %s",
                exc,
            )
            summary = UploadSummary(
                results=[UploadResult(album_name=str(exc.root), failed=1)]
            )
            logger.error(
                "full scan aborted: scan_errors=1 failed=%d duration_seconds=%.1f",
                summary.failed,
                time.monotonic() - scan_started,
            )
            return summary
        local_file_count = sum(len(batch.files) for batch in batches)
        logger.info(
            "full scan discovered: local_albums=%d local_files=%d",
            len(batches),
            local_file_count,
        )
        summary = self._uploader.sync(
            batches,
            mirror=self._config.sync.mode == "mirror",
            dry_run=self._config.sync.dry_run,
            should_stop=self._stop.is_set if respect_stop else None,
        )
        if respect_stop and self._stop.is_set():
            logger.info(
                "full scan interrupted by shutdown: uploaded=%d skipped=%d failed=%d "
                "duration_seconds=%.1f",
                summary.uploaded,
                summary.skipped,
                summary.failed,
                time.monotonic() - scan_started,
            )
            return summary
        logger.info(
            "full scan complete: mode=%s local_albums=%d local_files=%d "
            "uploaded=%d skipped=%d deleted_photos=%d deleted_albums=%d "
            "failed=%d duration_seconds=%.1f",
            self._config.sync.mode,
            len(batches),
            local_file_count,
            summary.uploaded,
            summary.skipped,
            summary.deleted_photos,
            summary.deleted_albums,
            summary.failed,
            time.monotonic() - scan_started,
        )
        return summary

    def process_paths(
        self, paths: Iterable[Path], *, complete: bool = False
    ) -> UploadSummary:
        """Upload the eligible files among ``paths`` (used for event flushes)."""

        if self._config.sync.mode == "mirror":
            return self.run_once(respect_stop=not complete)
        batches = self._build_event_batches(paths)
        summary = self._uploader.sync(
            batches, should_stop=None if complete else self._stop.is_set
        )
        if summary.uploaded or summary.failed:
            logger.info(
                "event flush: %d uploaded, %d failed",
                summary.uploaded,
                summary.failed,
            )
        return summary

    def delete_all_albums(self) -> int:
        """Delete every album on the frame and clear local markers."""

        albums = self._client.albums()
        logger.warning("deleting all %d Pix-Star album(s)", len(albums))
        self._client.delete_albums(albums)
        cleared = self._state.clear_all()
        logger.info("cleared %d local marker file(s)", cleared)
        return len(albums)

    # --- daemon loop -------------------------------------------------------

    def run(self, *, reset: bool = False, install_signal_handlers: bool = True) -> None:
        """Run the service until stopped (SIGINT/SIGTERM or :meth:`request_stop`)."""

        if install_signal_handlers:
            self._install_signal_handlers()

        self.login()
        if reset:
            self.delete_all_albums()

        # Start watching before the initial scan so files created during the
        # scan are not missed.
        watcher = self._start_watcher()
        try:
            try:
                self.run_once(respect_stop=not self._stop.is_set())
            except PixstarError as exc:
                logger.error("full scan failed; will retry on the next scan: %s", exc)
            self._loop()
        finally:
            try:
                if watcher is not None:
                    watcher.stop()
                self._flush_pending(force=True)
            finally:
                logger.info("service stopped")

    def request_stop(self) -> None:
        """Ask the running loop to terminate."""

        self._stop.set()

    # --- internals ---------------------------------------------------------

    def _loop(self) -> None:
        scan_interval = self._config.watch.scan_interval_seconds
        last_scan = time.monotonic()
        while not self._stop.is_set():
            self._flush_pending()
            if scan_interval > 0 and time.monotonic() - last_scan >= scan_interval:
                try:
                    self.run_once()
                except PixstarError as exc:
                    logger.error(
                        "full scan failed; will retry on the next scan: %s", exc
                    )
                last_scan = time.monotonic()
            self._stop.wait(_TICK_SECONDS)

    def _start_watcher(self) -> Watcher | None:
        if not self._config.watch.use_events:
            return None
        watcher = self._watcher_factory(
            list(self._config.input.roots), self._on_file_event
        )
        watcher.start()
        logger.info("watching %d root(s) for changes", len(self._config.input.roots))
        return watcher

    def _on_file_event(self, path: Path) -> None:
        with self._pending_lock:
            self._pending[Path(path)] = time.monotonic()

    def _flush_pending(self, *, force: bool = False) -> UploadSummary | None:
        settle = self._config.watch.settle_seconds
        now = time.monotonic()
        with self._pending_lock:
            ready = [
                path
                for path, seen in self._pending.items()
                if force or now - seen >= settle
            ]
            for path in ready:
                del self._pending[path]
        if not ready:
            return None
        try:
            return self.process_paths(ready, complete=force)
        except PixstarError as exc:
            if force:
                raise
            retry_at = time.monotonic() + max(settle, 5)
            with self._pending_lock:
                for path in ready:
                    self._pending[path] = retry_at
            logger.error("event flush failed; queued paths will be retried: %s", exc)
            return None

    def _build_event_batches(self, paths: Iterable[Path]) -> list[AlbumBatch]:
        roots = self._config.input.roots
        ignore_by_root: dict[Path, IgnoreMatcher] = {}
        grouped: dict[tuple[Path, Path], list[Path]] = {}

        for raw_path in paths:
            path = Path(raw_path)
            root = find_root(path, roots)
            if root is None:
                continue
            ignore = ignore_by_root.setdefault(root, self._ignore_for(root))
            if not is_eligible_file(path, root, ignore, self._options):
                continue
            grouped.setdefault((root, path.parent), []).append(path)

        batches: list[AlbumBatch] = []
        for (root, folder), files in grouped.items():
            album_name = album_name_for_folder(
                folder,
                root,
                root_album_name=self._options.root_album_name,
            )
            if album_name is None:
                continue
            batches.append(
                AlbumBatch(
                    album_name=album_name,
                    source_folder=folder,
                    root=root,
                    files=tuple(sorted(set(files))),
                )
            )
        return batches

    def _ignore_for(self, root: Path) -> IgnoreMatcher:
        ignore_file = Path(self._config.input.ignore_file)
        path = ignore_file if ignore_file.is_absolute() else Path(root) / ignore_file
        try:
            return IgnoreMatcher.from_file(path)
        except (OSError, UnicodeError) as exc:
            raise ScanError(root, exc) from exc

    def _install_signal_handlers(self) -> None:
        def handler(signum: int, _frame: object) -> None:
            logger.info("received signal %s, shutting down", signum)
            self.request_stop()

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                # Not in the main thread, or unsupported on this platform.
                logger.debug("could not install handler for signal %s", sig)
