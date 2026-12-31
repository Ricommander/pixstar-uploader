"""Read-only scanning of the input folders.

The scanner walks the configured roots (never writing to them), applies the
``.pixstarignore`` rules, extension and size filters, and groups the remaining
files by their immediate parent folder into :class:`AlbumBatch` objects.
"""

from __future__ import annotations

import logging
import os
import stat as stat_module
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from .ignore import IgnoreMatcher
from .models import AlbumBatch
from .naming import album_name_for_folder

logger = logging.getLogger(__name__)


class ScanError(OSError):
    """Raised when an input root cannot be traversed completely."""

    def __init__(self, root: Path, cause: Exception) -> None:
        self.root = root
        self.cause = cause
        super().__init__(f"could not traverse input root {root}: {cause}")


@dataclass(frozen=True)
class ScanOptions:
    """Filters and naming options used while scanning."""

    extensions: frozenset[str]
    min_file_size_kb: int = 0
    root_album_name: str | None = "Unsorted"

    def matches_extension(self, path: Path) -> bool:
        return path.suffix.lower() in self.extensions

    @property
    def min_file_size_bytes(self) -> int:
        return max(0, self.min_file_size_kb) * 1024


def scan_root(
    root: str | os.PathLike[str],
    ignore: IgnoreMatcher,
    options: ScanOptions,
) -> list[AlbumBatch]:
    """Scan a single input root, returning one batch per folder with files."""

    root_path = Path(root)
    batches: list[AlbumBatch] = []

    def raise_walk_error(error: OSError) -> None:
        raise ScanError(root_path, error)

    for dirpath, dirnames, filenames in os.walk(root_path, onerror=raise_walk_error):
        current = Path(dirpath)
        rel_dir = _relative(current, root_path)

        # Prune ignored sub-directories so we never descend into them. Sorting
        # keeps the walk (and the resulting albums) deterministic.
        dirnames[:] = sorted(
            d for d in dirnames if not ignore.is_ignored_dir(_join_rel(rel_dir, d))
        )

        album_name = album_name_for_folder(
            current,
            root_path,
            root_album_name=options.root_album_name,
        )
        if album_name is None:
            continue

        files = _eligible_files(current, rel_dir, sorted(filenames), ignore, options)
        if files:
            batches.append(
                AlbumBatch(
                    album_name=album_name,
                    source_folder=current,
                    root=root_path,
                    files=tuple(files),
                )
            )

    batches.sort(key=lambda b: (b.album_name, str(b.source_folder)))
    return batches


def scan_roots(
    roots: Iterable[str | os.PathLike[str]],
    options: ScanOptions,
    ignore_for: Callable[[Path], IgnoreMatcher] | None = None,
) -> list[AlbumBatch]:
    """Scan several roots. ``ignore_for`` yields the matcher for each root."""

    if ignore_for is None:

        def ignore_for(_root: Path) -> IgnoreMatcher:
            return IgnoreMatcher.empty()

    batches: list[AlbumBatch] = []
    for root in roots:
        root_path = Path(root)
        if not root_path.is_dir():
            logger.warning("input root does not exist, skipping: %s", root_path)
            continue
        batches.extend(scan_root(root_path, ignore_for(root_path), options))
    return batches


def is_eligible_file(
    path: str | os.PathLike[str],
    root: str | os.PathLike[str],
    ignore: IgnoreMatcher,
    options: ScanOptions,
) -> bool:
    """Whether a single file qualifies for upload (used for filesystem events)."""

    file_path = Path(path)
    root_path = Path(root)
    try:
        rel = file_path.relative_to(root_path)
    except ValueError:
        return False
    if not options.matches_extension(file_path):
        return False
    if ignore.is_ignored(rel):
        return False
    try:
        stat = file_path.stat()
    except FileNotFoundError:
        return False
    except OSError as exc:
        logger.warning("could not inspect event candidate %s: %s", file_path, exc)
        return True
    if not _is_regular_file(stat.st_mode):
        return False
    return stat.st_size >= options.min_file_size_bytes


def find_root(
    path: str | os.PathLike[str],
    roots: Iterable[str | os.PathLike[str]],
) -> Path | None:
    """Return the input root that contains ``path``, if any."""

    file_path = Path(path)
    for root in roots:
        root_path = Path(root)
        if file_path == root_path or file_path.is_relative_to(root_path):
            return root_path
    return None


# --- internals -------------------------------------------------------------


def _eligible_files(
    current: Path,
    rel_dir: str,
    filenames: Iterable[str],
    ignore: IgnoreMatcher,
    options: ScanOptions,
) -> list[Path]:
    files: list[Path] = []
    for name in filenames:
        file_path = current / name
        if not options.matches_extension(file_path):
            continue
        if ignore.is_ignored(_join_rel(rel_dir, name)):
            continue
        try:
            file_stat = file_path.stat()
        except OSError as exc:
            logger.warning("could not inspect %s during scan: %s", file_path, exc)
            files.append(file_path)
            continue
        if not _is_regular_file(file_stat.st_mode):
            continue
        if file_stat.st_size < options.min_file_size_bytes:
            logger.debug("skipping file below size threshold: %s", file_path)
            continue
        files.append(file_path)
    return files


def _relative(current: Path, root: Path) -> str:
    rel = current.relative_to(root)
    text = rel.as_posix()
    return "" if text == "." else text


def _join_rel(rel_dir: str, name: str) -> str:
    return f"{rel_dir}/{name}" if rel_dir else name


def _is_regular_file(mode: int) -> bool:
    return stat_module.S_ISREG(mode)
