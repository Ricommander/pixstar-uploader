"""HTML parsing for the Pix-Star web responses.

These functions are deliberately free of any I/O so they can be tested directly
against the recorded HTML fixtures in ``tests/data``.
"""

from __future__ import annotations

from lxml import etree

from .models import Album, Photo

#: Sentinel body the server returns when reading past the last photo page.
_NO_MORE_SENTINEL = "no-more"
_ALBUM_ID_PREFIX = "album_id_"


def _has_class(name: str) -> str:
    """XPath fragment that matches an element carrying CSS class ``name``."""

    return f'contains(concat(" ", normalize-space(@class), " "), " {name} ")'


def _document(content: bytes | str) -> etree._Element:
    data = content.encode("utf-8") if isinstance(content, str) else content
    return etree.fromstring(data, etree.HTMLParser())


def parse_albums(content: bytes | str) -> list[Album]:
    """Parse the album list page into :class:`Album` objects."""

    doc = _document(content)
    albums: list[Album] = []
    for anchor in doc.xpath(f'//a[{_has_class("album_title")}]'):
        id_holder = anchor.xpath(
            f'ancestor-or-self::*[starts-with(@id, "{_ALBUM_ID_PREFIX}")][1]'
        )
        if not id_holder:
            continue
        album_id = id_holder[0].get("id", "")[len(_ALBUM_ID_PREFIX) :]
        name = (anchor.text or "").strip()
        if album_id and name:
            albums.append(Album(id=album_id, name=name))
    return albums


def parse_album_photos(content: bytes | str) -> list[Photo]:
    """Parse one page of an album into :class:`Photo` objects.

    Returns an empty list for the server's "empty" and "no-more" sentinels.
    """

    text = content.decode("utf-8") if isinstance(content, bytes) else content
    if not text.strip() or text.strip() == _NO_MORE_SENTINEL:
        return []

    doc = _document(text)
    photos: list[Photo] = []
    for item in doc.xpath(f'//li[{_has_class("album-image")}]'):
        checkbox = item.xpath(
            f'.//input[@type="checkbox"][{_has_class("image-checkbox")}]'
        )
        title = item.xpath(f'.//*[{_has_class("photo_title")}]')
        if not checkbox or not title:
            continue
        photo_id = checkbox[0].get("value")
        name = title[0].get("title")
        if photo_id and name:
            photos.append(Photo(id=photo_id, name=name))
    return photos
