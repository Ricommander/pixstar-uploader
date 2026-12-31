"""Tests for :mod:`pixstar_uploader.scanner`."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest

from pixstar_uploader.ignore import IgnoreMatcher
from pixstar_uploader.scanner import (
    ScanError,
    ScanOptions,
    find_root,
    is_eligible_file,
    scan_root,
    scan_roots,
)

OPTIONS = ScanOptions(extensions=frozenset({".jpg", ".png"}))


def _touch(path: Path, size: int = 1) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def test_groups_files_by_immediate_folder(tmp_path: Path) -> None:
    root = tmp_path / "media"
    _touch(root / "2002" / "Kuba" / "Varadero" / "Strand.jpg")
    _touch(root / "2002" / "Kuba" / "Varadero" / "Meer.jpg")
    _touch(root / "2002" / "Kuba" / "Havanna.jpg")

    batches = scan_root(root, IgnoreMatcher.empty(), OPTIONS)

    by_name = {b.album_name: b for b in batches}
    assert set(by_name) == {"2002_Kuba", "2002_Kuba_Varadero"}
    assert by_name["2002_Kuba_Varadero"].filenames == ("Meer.jpg", "Strand.jpg")
    assert by_name["2002_Kuba"].filenames == ("Havanna.jpg",)
    assert by_name["2002_Kuba_Varadero"].source_folder == (
        root / "2002" / "Kuba" / "Varadero"
    )


def test_only_configured_extensions_are_returned(tmp_path: Path) -> None:
    root = tmp_path / "media"
    _touch(root / "album" / "keep.jpg")
    _touch(root / "album" / "keep.PNG")
    _touch(root / "album" / "skip.txt")
    _touch(root / "album" / "skip.mp4")

    batches = scan_root(root, IgnoreMatcher.empty(), OPTIONS)

    assert len(batches) == 1
    assert batches[0].filenames == ("keep.PNG", "keep.jpg")


def test_scan_retains_candidate_when_stat_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    root = tmp_path / "media"
    candidate = _touch(root / "album" / "unreadable.jpg")
    original_stat = Path.stat

    def fail_candidate(path: Path, *args, **kwargs):
        if path == candidate:
            raise OSError("metadata temporarily unavailable")
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", fail_candidate)

    with caplog.at_level(logging.WARNING):
        batches = scan_root(root, IgnoreMatcher.empty(), OPTIONS)

    assert len(batches) == 1
    assert batches[0].files == (candidate,)
    assert "could not inspect" in caplog.text


def test_scan_root_reports_traversal_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "media"
    root.mkdir()

    def failing_walk(*args, **kwargs):
        kwargs["onerror"](PermissionError("root is temporarily unavailable"))
        raise AssertionError("onerror unexpectedly returned")

    monkeypatch.setattr("pixstar_uploader.scanner.os.walk", failing_walk)

    with pytest.raises(ScanError, match="root is temporarily unavailable"):
        scan_root(root, IgnoreMatcher.empty(), OPTIONS)


def test_ignore_rules_exclude_files_and_prune_dirs(tmp_path: Path) -> None:
    root = tmp_path / "media"
    _touch(root / "album" / "good.jpg")
    _touch(root / "album" / "my_screenshot.jpg")
    _touch(root / "album" / "cache" / "thumb.jpg")
    matcher = IgnoreMatcher.from_lines(["*screenshot*", "cache"])

    batches = scan_root(root, matcher, OPTIONS)

    assert len(batches) == 1
    assert batches[0].album_name == "album"
    assert batches[0].filenames == ("good.jpg",)


def test_min_size_filter(tmp_path: Path) -> None:
    root = tmp_path / "media"
    _touch(root / "album" / "small.jpg", size=10)
    _touch(root / "album" / "big.jpg", size=5000)
    options = ScanOptions(extensions=frozenset({".jpg"}), min_file_size_kb=1)

    batches = scan_root(root, IgnoreMatcher.empty(), options)

    assert batches[0].filenames == ("big.jpg",)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFOs are not supported")
def test_scan_skips_non_regular_files(tmp_path: Path) -> None:
    root = tmp_path / "media"
    album = root / "album"
    album.mkdir(parents=True)
    os.mkfifo(album / "pipe.jpg")

    batches = scan_root(root, IgnoreMatcher.empty(), OPTIONS)

    assert batches == []


def test_root_level_files_use_fallback_album(tmp_path: Path) -> None:
    root = tmp_path / "media"
    _touch(root / "loose.jpg")

    batches = scan_root(root, IgnoreMatcher.empty(), OPTIONS)

    assert batches[0].album_name == "Unsorted"
    assert batches[0].filenames == ("loose.jpg",)


def test_root_level_files_skipped_when_fallback_none(tmp_path: Path) -> None:
    root = tmp_path / "media"
    _touch(root / "loose.jpg")
    _touch(root / "album" / "in_folder.jpg")
    options = ScanOptions(extensions=frozenset({".jpg"}), root_album_name=None)

    batches = scan_root(root, IgnoreMatcher.empty(), options)

    assert [b.album_name for b in batches] == ["album"]


def test_empty_folders_produce_no_batch(tmp_path: Path) -> None:
    root = tmp_path / "media"
    (root / "empty").mkdir(parents=True)
    _touch(root / "album" / "a.jpg")

    batches = scan_root(root, IgnoreMatcher.empty(), OPTIONS)

    assert [b.album_name for b in batches] == ["album"]


def test_scan_roots_combines_and_skips_missing(tmp_path: Path) -> None:
    root_a = tmp_path / "a"
    root_b = tmp_path / "b"
    _touch(root_a / "2002" / "x.jpg")
    _touch(root_b / "2003" / "y.jpg")
    missing = tmp_path / "missing"

    batches = scan_roots([root_a, missing, root_b], OPTIONS)

    assert {b.album_name for b in batches} == {"2002", "2003"}


def test_scan_roots_uses_per_root_ignore(tmp_path: Path) -> None:
    root = tmp_path / "media"
    _touch(root / "album" / "good.jpg")
    _touch(root / "album" / "bad.jpg")

    def ignore_for(_root: Path) -> IgnoreMatcher:
        return IgnoreMatcher.from_lines(["bad.jpg"])

    batches = scan_roots([root], OPTIONS, ignore_for=ignore_for)

    assert batches[0].filenames == ("good.jpg",)


def test_is_eligible_file(tmp_path: Path) -> None:
    root = tmp_path / "media"
    good = _touch(root / "album" / "good.jpg")
    wrong_ext = _touch(root / "album" / "note.txt")
    ignored = _touch(root / "album" / "my_screenshot.jpg")
    matcher = IgnoreMatcher.from_lines(["*screenshot*"])

    assert is_eligible_file(good, root, matcher, OPTIONS) is True
    assert is_eligible_file(wrong_ext, root, matcher, OPTIONS) is False
    assert is_eligible_file(ignored, root, matcher, OPTIONS) is False
    assert is_eligible_file(root / "album", root, matcher, OPTIONS) is False
    assert is_eligible_file(tmp_path / "outside.jpg", root, matcher, OPTIONS) is False


def test_find_root(tmp_path: Path) -> None:
    root_a = tmp_path / "a"
    root_b = tmp_path / "b"

    assert find_root(root_a / "x" / "y.jpg", [root_a, root_b]) == root_a
    assert find_root(root_b / "y.jpg", [root_a, root_b]) == root_b
    assert find_root(tmp_path / "c" / "z.jpg", [root_a, root_b]) is None
