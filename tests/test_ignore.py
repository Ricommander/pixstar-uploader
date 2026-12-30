"""Tests for :mod:`pixstar_uploader.ignore`."""

from __future__ import annotations

from pathlib import Path

from pixstar_uploader.ignore import IgnoreMatcher

# The patterns shipped in the repository's .pixstarignore example.
SAMPLE_PATTERNS = [
    "temp",
    "tmp",
    ".cache",
    "**/_duplicates",
    "Thumbs.db",
    "**/.trashed*",
    ".trashed*",
    "*screenshot*",
    "**/thumbnails",
    "**/cache",
]


def test_empty_matcher_ignores_nothing() -> None:
    matcher = IgnoreMatcher.empty()

    assert matcher.is_ignored("2002/Kuba/Strand.jpg") is False


def test_named_folder_is_ignored_at_any_depth() -> None:
    matcher = IgnoreMatcher.from_lines(SAMPLE_PATTERNS)

    assert matcher.is_ignored("temp/a.jpg") is True
    assert matcher.is_ignored("2002/temp/a.jpg") is True
    assert matcher.is_ignored("2002/Kuba/cache/a.jpg") is True


def test_substring_and_glob_patterns() -> None:
    matcher = IgnoreMatcher.from_lines(SAMPLE_PATTERNS)

    assert matcher.is_ignored("2002/my_screenshot_1.png") is True
    assert matcher.is_ignored("2002/.trashed-123.jpg") is True
    assert matcher.is_ignored("2002/_duplicates/a.jpg") is True


def test_regular_file_is_not_ignored() -> None:
    matcher = IgnoreMatcher.from_lines(SAMPLE_PATTERNS)

    assert matcher.is_ignored("2002/Kuba/Varadero/Strand.jpg") is False


def test_negation_reincludes_file() -> None:
    matcher = IgnoreMatcher.from_lines(["*.png", "!keep.png"])

    assert matcher.is_ignored("a/photo.png") is True
    assert matcher.is_ignored("a/keep.png") is False


def test_directory_only_rule_matches_dir() -> None:
    matcher = IgnoreMatcher.from_lines(["drafts/"])

    assert matcher.is_ignored_dir("2002/drafts") is True
    # A *file* named "drafts" is not matched by a directory-only rule.
    assert matcher.is_ignored("2002/drafts") is False


def test_is_ignored_dir_for_named_folder() -> None:
    matcher = IgnoreMatcher.from_lines(SAMPLE_PATTERNS)

    assert matcher.is_ignored_dir("2002/cache") is True
    assert matcher.is_ignored_dir("2002/Kuba") is False


def test_accepts_windows_separators_and_path_objects() -> None:
    matcher = IgnoreMatcher.from_lines(["cache"])

    assert matcher.is_ignored(Path("2002") / "cache" / "a.jpg") is True
    assert matcher.is_ignored("2002\\cache\\a.jpg") is True


def test_from_file_reads_patterns(tmp_path: Path) -> None:
    ignore_file = tmp_path / ".pixstarignore"
    ignore_file.write_text("# comment\ncache\n\n*.tmp\n", encoding="utf-8")

    matcher = IgnoreMatcher.from_file(ignore_file)

    assert matcher.is_ignored("a/cache/b.jpg") is True
    assert matcher.is_ignored("a/b.tmp") is True
    assert matcher.is_ignored("a/b.jpg") is False


def test_from_file_missing_is_empty(tmp_path: Path) -> None:
    matcher = IgnoreMatcher.from_file(tmp_path / "does-not-exist")

    assert matcher.is_ignored("anything.jpg") is False
