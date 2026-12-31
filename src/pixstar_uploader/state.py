"""Per-album upload markers ("manifests").

Because the input folders are read-only, the record of what has already been
uploaded is kept in a separate, writable ``state_dir``. There is one JSON marker
file per album, named after the album so it is easy to find. Deleting a marker
file makes the uploader treat that whole folder as new again on the next scan --
this is the intended "re-upload a single folder" mechanism.

Markers are the authoritative local record; no network round-trip is needed to
decide whether a file still has to be uploaded.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

_ILLEGAL_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_MAX_STEM_LEN = 191  # leave room for an optional "-<8 hex>" suffix and ".json"


@dataclass(frozen=True)
class TrackedFile:
    path: str | None
    name: str
    sha256: str | None = None
    remote_id: str | None = None


class ManifestStore:
    """Stores and queries per-album upload markers under ``state_dir``."""

    def __init__(self, state_dir: str | os.PathLike[str]) -> None:
        self._dir = Path(state_dir)
        self._lock = threading.RLock()

    @property
    def directory(self) -> Path:
        return self._dir

    def manifest_path(self, album_name: str) -> Path:
        """Filesystem path of the marker file for ``album_name``."""

        return self._dir / f"{_safe_stem(album_name)}.json"

    def has_album(self, album_name: str) -> bool:
        return self.manifest_path(album_name).is_file()

    def tracked_albums(self) -> set[str]:
        """Album names with valid local markers, including empty markers."""

        if not self._dir.is_dir():
            return set()
        albums = set()
        for path in self._dir.glob("*.json"):
            data = self._load_path(path)
            album_name = data.get("album")
            if isinstance(album_name, str) and album_name:
                albums.add(album_name)
        return albums

    def tracked_files(self, album_name: str) -> list[TrackedFile]:
        """Return tracked files, adapting older filename-only markers."""

        data = self._load(album_name)
        raw_files = data.get("files")
        if isinstance(raw_files, list):
            result = []
            for item in raw_files:
                if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                    continue
                path = item.get("path")
                digest = item.get("sha256")
                result.append(
                    TrackedFile(
                        path=path if isinstance(path, str) else None,
                        name=item["name"],
                        sha256=digest if isinstance(digest, str) else None,
                        remote_id=(
                            item.get("remote_id")
                            if isinstance(item.get("remote_id"), str)
                            else None
                        ),
                    )
                )
            return result

        source_folder = data.get("source_folder")
        names = data.get("uploaded", [])
        if not isinstance(names, list):
            return []
        return [
            TrackedFile(
                path=(
                    str(Path(source_folder) / name)
                    if isinstance(source_folder, str)
                    else None
                ),
                name=name,
            )
            for name in names
            if isinstance(name, str)
        ]

    def set_tracked_files(self, album_name: str, files: Iterable[TrackedFile]) -> None:
        """Replace the tracked file snapshot while retaining album ownership."""

        file_list = list(files)
        with self._lock:
            data = self._load(album_name)
            data["album"] = album_name
            data["files"] = [
                {
                    "path": item.path,
                    "name": item.name,
                    "sha256": item.sha256,
                    "remote_id": item.remote_id,
                }
                for item in file_list
            ]
            data["uploaded"] = sorted({item.name for item in file_list})
            data["updated_at"] = datetime.now(timezone.utc).isoformat()
            self._save(album_name, data)

    def uploaded_names(self, album_name: str) -> set[str]:
        """Filenames already uploaded for ``album_name`` (empty if no marker)."""

        with self._lock:
            return set(self._load(album_name).get("uploaded", []))

    def mark_uploaded(
        self,
        album_name: str,
        name: str,
        *,
        source_folder: str | os.PathLike[str] | None = None,
        source_path: str | os.PathLike[str] | None = None,
        sha256: str | None = None,
        remote_id: str | None = None,
    ) -> None:
        with self._lock:
            data = self._load(album_name)
            uploaded = set(data.get("uploaded", []))
            uploaded.add(name)
            data["album"] = album_name
            data["uploaded"] = sorted(uploaded)
            if source_folder is not None:
                data["source_folder"] = str(source_folder)
            if source_path is not None:
                records = self.tracked_files(album_name)
                record = TrackedFile(
                    path=str(source_path),
                    name=name,
                    sha256=sha256,
                    remote_id=remote_id,
                )
                records = [
                    item
                    for item in records
                    if not (
                        item.path == record.path
                        and item.name == record.name
                        and item.sha256 == record.sha256
                    )
                ]
                records.append(record)
                data["files"] = [
                    {
                        "path": item.path,
                        "name": item.name,
                        "sha256": item.sha256,
                        "remote_id": item.remote_id,
                    }
                    for item in records
                ]
            data["updated_at"] = datetime.now(timezone.utc).isoformat()
            self._save(album_name, data)

    def mark_many_uploaded(
        self,
        album_name: str,
        names: Iterable[str],
        *,
        source_folder: str | os.PathLike[str] | None = None,
    ) -> None:
        """Add ``names`` to the album's marker and persist atomically."""

        names = list(names)
        if not names:
            return
        with self._lock:
            data = self._load(album_name)
            uploaded = set(data.get("uploaded", []))
            uploaded.update(names)
            data["album"] = album_name
            if source_folder is not None:
                data["source_folder"] = str(source_folder)
            data["uploaded"] = sorted(uploaded)
            data["updated_at"] = datetime.now(timezone.utc).isoformat()
            self._save(album_name, data)

    def clear_album(self, album_name: str) -> bool:
        """Delete a single album's marker. Returns ``True`` if one existed."""

        with self._lock:
            path = self.manifest_path(album_name)
            try:
                path.unlink()
                return True
            except FileNotFoundError:
                return False

    def clear_all(self) -> int:
        """Delete every marker. Returns the number removed."""

        with self._lock:
            if not self._dir.is_dir():
                return 0
            removed = 0
            for path in self._dir.glob("*.json"):
                try:
                    path.unlink()
                    removed += 1
                except FileNotFoundError:
                    pass
            return removed

    # --- internals ---------------------------------------------------------

    def _load(self, album_name: str) -> dict:
        return self._load_path(self.manifest_path(album_name))

    def _load_path(self, path: Path) -> dict:
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            # A corrupt marker is treated as empty: better to risk a re-upload
            # than to crash the daemon.
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, album_name: str, data: dict) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        path = self.manifest_path(album_name)
        tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
        try:
            tmp.write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            os.replace(tmp, path)  # atomic on POSIX and Windows
        except OSError:
            tmp.unlink(missing_ok=True)
            raise


def _safe_stem(album_name: str) -> str:
    """A filesystem-safe, human-readable stem for an album marker file.

    Clean album names map to themselves. Names containing characters that are
    illegal in filenames -- or that are excessively long -- get a short hash
    suffix to keep them unique.
    """

    sanitised = _ILLEGAL_CHARS.sub("_", album_name).strip(" .")
    needs_hash = sanitised != album_name or len(sanitised) > _MAX_STEM_LEN
    if len(sanitised) > _MAX_STEM_LEN:
        sanitised = sanitised[:_MAX_STEM_LEN]
    if not sanitised:
        sanitised = "album"
        needs_hash = True
    if needs_hash:
        digest = hashlib.sha1(album_name.encode("utf-8")).hexdigest()[:8]
        return f"{sanitised}-{digest}"
    return sanitised
