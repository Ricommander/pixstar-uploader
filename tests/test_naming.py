"""Tests for :mod:`pixstar_uploader.naming`."""

from __future__ import annotations

from pathlib import Path

import pytest

from pixstar_uploader.naming import album_name_for_file, album_name_for_folder

ROOT = Path("/media/storage_media")


def test_nested_folder_name_matches_spec_example() -> None:
    folder = ROOT / "2002" / "Kuba" / "Varadero"

    assert album_name_for_folder(folder, ROOT) == "2002_Kuba_Varadero"


def test_single_level_folder() -> None:
    assert album_name_for_folder(ROOT / "2002", ROOT) == "2002"


def test_root_folder_uses_fallback_album() -> None:
    assert album_name_for_folder(ROOT, ROOT) == "Unsortiert"


def test_root_folder_with_none_fallback_is_skipped() -> None:
    assert album_name_for_folder(ROOT, ROOT, root_album_name=None) is None


def test_album_separator_is_fixed_to_underscore() -> None:
    folder = ROOT / "2002" / "Kuba"

    assert album_name_for_folder(folder, ROOT) == "2002_Kuba"


def test_folder_outside_root_raises() -> None:
    with pytest.raises(ValueError):
        album_name_for_folder(Path("/somewhere/else"), ROOT)


def test_album_name_for_file_uses_parent_folder() -> None:
    file_path = ROOT / "2002" / "Kuba" / "Varadero" / "Strand.jpg"

    assert album_name_for_file(file_path, ROOT) == "2002_Kuba_Varadero"


def test_album_name_for_file_directly_in_root() -> None:
    file_path = ROOT / "loose.jpg"

    assert album_name_for_file(file_path, ROOT) == "Unsortiert"
