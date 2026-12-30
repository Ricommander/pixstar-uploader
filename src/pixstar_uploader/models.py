"""Shared value objects passed between the scanner and the uploader."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AlbumBatch:
    """All eligible files found directly inside a single source folder.

    One source folder maps to exactly one Pix-Star album. ``files`` contains
    only the images that live *directly* in ``source_folder`` -- images in
    sub-folders belong to their own albums.
    """

    album_name: str
    source_folder: Path
    root: Path
    files: tuple[Path, ...]

    @property
    def filenames(self) -> tuple[str, ...]:
        return tuple(path.name for path in self.files)
