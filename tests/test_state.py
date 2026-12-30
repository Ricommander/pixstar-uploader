"""Tests for :mod:`pixstar_uploader.state`."""

from __future__ import annotations

import json
from pathlib import Path

from pixstar_uploader.state import ManifestStore


def test_unknown_album_has_no_uploads(tmp_path: Path) -> None:
    store = ManifestStore(tmp_path)

    assert store.has_album("2002_Kuba") is False
    assert store.uploaded_names("2002_Kuba") == set()


def test_mark_uploaded_persists(tmp_path: Path) -> None:
    store = ManifestStore(tmp_path)

    store.mark_uploaded("2002_Kuba", "Strand.jpg", source_folder="/media/2002/Kuba")

    assert store.has_album("2002_Kuba") is True
    assert store.uploaded_names("2002_Kuba") == {"Strand.jpg"}

    # A fresh store instance reads the same persisted state.
    reloaded = ManifestStore(tmp_path)
    assert reloaded.uploaded_names("2002_Kuba") == {"Strand.jpg"}


def test_tracked_file_metadata_persists(tmp_path: Path) -> None:
    store = ManifestStore(tmp_path)
    source = tmp_path / "media" / "new-name.jpg"

    store.mark_uploaded(
        "new-album",
        source.name,
        source_folder=source.parent,
        source_path=source,
        sha256="abc123",
        remote_id="photo-1",
    )

    reloaded = ManifestStore(tmp_path)
    assert reloaded.tracked_albums() == {"new-album"}
    assert reloaded.tracked_files("new-album")[0].path == str(source)
    assert reloaded.tracked_files("new-album")[0].sha256 == "abc123"
    assert reloaded.tracked_files("new-album")[0].remote_id == "photo-1"


def test_legacy_marker_exposes_tracked_paths(tmp_path: Path) -> None:
    store = ManifestStore(tmp_path)
    store.mark_uploaded("old-album", "old.jpg", source_folder="/media/old")

    tracked = store.tracked_files("old-album")

    assert len(tracked) == 1
    assert tracked[0].path == str(Path("/media/old") / "old.jpg")
    assert tracked[0].sha256 is None


def test_mark_many_accumulates(tmp_path: Path) -> None:
    store = ManifestStore(tmp_path)

    store.mark_uploaded("a", "1.jpg")
    store.mark_many_uploaded("a", ["2.jpg", "3.jpg"])
    store.mark_uploaded("a", "1.jpg")  # idempotent

    assert store.uploaded_names("a") == {"1.jpg", "2.jpg", "3.jpg"}


def test_mark_many_empty_is_noop(tmp_path: Path) -> None:
    store = ManifestStore(tmp_path)

    store.mark_many_uploaded("a", [])

    assert store.has_album("a") is False


def test_manifest_is_valid_json_with_metadata(tmp_path: Path) -> None:
    store = ManifestStore(tmp_path)

    store.mark_uploaded("2002_Kuba", "Strand.jpg", source_folder="/media/2002/Kuba")

    data = json.loads(store.manifest_path("2002_Kuba").read_text(encoding="utf-8"))
    assert data["album"] == "2002_Kuba"
    assert data["source_folder"] == "/media/2002/Kuba"
    assert data["uploaded"] == ["Strand.jpg"]
    assert "updated_at" in data


def test_clear_album_triggers_reupload(tmp_path: Path) -> None:
    store = ManifestStore(tmp_path)
    store.mark_uploaded("a", "1.jpg")

    assert store.clear_album("a") is True
    assert store.has_album("a") is False
    assert store.uploaded_names("a") == set()
    # Clearing a non-existent album is harmless.
    assert store.clear_album("a") is False


def test_clear_all(tmp_path: Path) -> None:
    store = ManifestStore(tmp_path)
    store.mark_uploaded("a", "1.jpg")
    store.mark_uploaded("b", "2.jpg")

    assert store.clear_all() == 2
    assert store.uploaded_names("a") == set()
    assert store.uploaded_names("b") == set()


def test_clear_all_on_missing_dir(tmp_path: Path) -> None:
    store = ManifestStore(tmp_path / "not-created-yet")

    assert store.clear_all() == 0


def test_corrupt_marker_is_treated_as_empty(tmp_path: Path) -> None:
    store = ManifestStore(tmp_path)
    store.mark_uploaded("a", "1.jpg")
    store.manifest_path("a").write_text("{not json", encoding="utf-8")

    assert store.uploaded_names("a") == set()


def test_album_name_with_illegal_chars_is_safe_and_unique(tmp_path: Path) -> None:
    store = ManifestStore(tmp_path)

    # Two names that would collide after naive sanitisation must not clash.
    store.mark_uploaded("a:b", "1.jpg")
    store.mark_uploaded("a/b", "2.jpg")

    assert store.uploaded_names("a:b") == {"1.jpg"}
    assert store.uploaded_names("a/b") == {"2.jpg"}
    # No path separators leak into the filename.
    for path in tmp_path.glob("*.json"):
        assert path.parent == tmp_path


def test_clean_album_name_maps_to_readable_file(tmp_path: Path) -> None:
    store = ManifestStore(tmp_path)

    store.mark_uploaded("2002_Kuba_Varadero", "x.jpg")

    assert store.manifest_path("2002_Kuba_Varadero").name == "2002_Kuba_Varadero.json"
