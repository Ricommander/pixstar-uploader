"""Derivation of Pix-Star album names from the local folder structure.

The album name of a folder is its path *relative to the input root*, with the
path components joined by a separator::

    root  = /media/storage_media
    folder= /media/storage_media/2002/Kuba/Varadero
    album = "2002_Kuba_Varadero"

Files lying directly in a root have no sub-folder; they map to a configurable
fallback album (or are skipped when that fallback is ``None``).
"""

from __future__ import annotations

from pathlib import Path, PurePath


def album_name_for_folder(
    folder: str | PurePath,
    root: str | PurePath,
    *,
    root_album_name: str | None = "Unsortiert",
) -> str | None:
    """Return the album name for ``folder``, or ``None`` if it should be skipped.

    Raises :class:`ValueError` if ``folder`` is not located inside ``root``.
    """

    folder_path = Path(folder)
    root_path = Path(root)

    relative = folder_path.relative_to(root_path)
    parts = [part for part in relative.parts if part not in ("", ".")]
    if not parts:
        return root_album_name
    return "_".join(parts)


def album_name_for_file(
    file_path: str | PurePath,
    root: str | PurePath,
    *,
    root_album_name: str | None = "Unsortiert",
) -> str | None:
    """Album name for the folder a single file lives in."""

    return album_name_for_folder(
        Path(file_path).parent,
        root,
        root_album_name=root_album_name,
    )
