"""Tests for :mod:`pixstar_uploader.pixstar.parsing` using recorded fixtures."""

from __future__ import annotations

from pathlib import Path

from pixstar_uploader.pixstar.models import Album, Photo
from pixstar_uploader.pixstar.parsing import parse_album_photos, parse_albums


def test_parse_albums(data_dir: Path) -> None:
    content = (data_dir / "albums_list.html").read_bytes()

    albums = parse_albums(content)

    assert albums == [Album(id="4342523", name="Test Album")]


def test_parse_albums_empty_document() -> None:
    assert parse_albums("<html><body></body></html>") == []


def test_parse_album_photos(data_dir: Path) -> None:
    content = (data_dir / "album_web.html").read_bytes()

    photos = parse_album_photos(content)

    assert photos == [
        Photo(id="335372090", name="final_dsc1458_122.jpg"),
        Photo(id="335372089", name="_dsc1614_121.jpg"),
        Photo(id="335372088", name="_dsc1613_120.jpg"),
        Photo(id="335372087", name="_dsc1610_119.jpg"),
    ]


def test_parse_album_photos_empty_sentinel(data_dir: Path) -> None:
    content = (data_dir / "album_web_empty.html").read_bytes()

    assert parse_album_photos(content) == []


def test_parse_album_photos_no_more_sentinel(data_dir: Path) -> None:
    content = (data_dir / "album_web_end.html").read_bytes()

    assert parse_album_photos(content) == []


def test_parse_album_photos_accepts_str() -> None:
    assert parse_album_photos("no-more") == []
    assert parse_album_photos("   ") == []
