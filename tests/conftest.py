"""Shared pytest fixtures and test doubles."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import IO, Any

import pytest

from pixstar_uploader.pixstar.errors import PixstarError
from pixstar_uploader.pixstar.models import Album, Photo

DATA_DIR = Path(__file__).parent / "data"


class FakeResponse:
    """Minimal stand-in for :class:`requests.Response`."""

    def __init__(
        self,
        status_code: int = 200,
        *,
        url: str = "",
        content: bytes | str = b"",
    ) -> None:
        self.status_code = status_code
        self.url = url
        self.content = content.encode("utf-8") if isinstance(content, str) else content
        self.text = self.content.decode("utf-8", "replace")


Handler = Callable[[str, dict[str, Any]], FakeResponse]


class FakeSession:
    """Records requests and replies via URL-substring routes (no network)."""

    def __init__(self, cookies: dict[str, str] | None = None) -> None:
        self.cookies: dict[str, str] = dict(cookies or {})
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self._routes: list[tuple[str, str, FakeResponse | Handler]] = []

    def add(self, method: str, contains: str, response: FakeResponse | Handler) -> None:
        self._routes.append((method.upper(), contains, response))

    def _respond(self, method: str, url: str, kwargs: dict[str, Any]) -> FakeResponse:
        self.calls.append((method, url, kwargs))
        for route_method, contains, response in self._routes:
            if route_method == method and contains in url:
                return response(url, kwargs) if callable(response) else response
        return FakeResponse(status_code=200, url=url)

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        return self._respond("GET", url, kwargs)

    def post(self, url: str, **kwargs: Any) -> FakeResponse:
        return self._respond("POST", url, kwargs)

    def last_call(self, method: str) -> tuple[str, str, dict[str, Any]]:
        for call in reversed(self.calls):
            if call[0] == method.upper():
                return call
        raise AssertionError(f"no {method} call recorded")


class FakeClient:
    """In-memory stand-in for :class:`PixstarClient` used by higher-level tests."""

    def __init__(
        self,
        existing_albums: Iterable[str] = (),
        *,
        fail_uploads: Iterable[str] = (),
        fail_create: Iterable[str] = (),
        fail_delete_photos: bool = False,
    ) -> None:
        self._albums: dict[str, Album] = {
            name: Album(id=str(index), name=name)
            for index, name in enumerate(existing_albums)
        }
        self.fail_uploads = set(fail_uploads)
        self.fail_create = set(fail_create)
        self.fail_delete_photos = fail_delete_photos
        self.photos: dict[str, list[Photo]] = {}
        self.uploaded: list[tuple[str, str]] = []
        self.created: list[str] = []
        self.deleted: list[list[str]] = []
        self.deleted_photos: list[tuple[str, str]] = []
        self.login_calls = 0
        self._next_id = 1000

    def login(self, username: str, password: str) -> None:
        self.login_calls += 1

    def albums(self) -> list[Album]:
        return list(self._albums.values())

    def albums_by_name(self) -> dict[str, Album]:
        return dict(self._albums)

    def get_album(self, name: str) -> Album | None:
        return self._albums.get(name)

    def create_album(self, name: str) -> Album:
        if name in self.fail_create:
            raise PixstarError(f"cannot create {name}")
        album = Album(id=str(self._next_id), name=name)
        self._next_id += 1
        self._albums[name] = album
        self.created.append(name)
        return album

    def delete_albums(self, albums: Iterable[Album]) -> None:
        album_list = list(albums)
        self.deleted.append([a.name for a in album_list])
        for album in album_list:
            self._albums.pop(album.name, None)
            self.photos.pop(album.name, None)

    def album_photos(self, album: Album) -> list[Photo]:
        return list(self.photos.get(album.name, []))

    def album_photo_names(self, album: Album) -> set[str]:
        return {photo.name for photo in self.album_photos(album)}

    def upload_photo(
        self, album: Album, fileobj: IO[bytes], name: str, mime_type: str
    ) -> None:
        if name in self.fail_uploads:
            raise PixstarError(f"upload failed for {name}")
        self.uploaded.append((album.name, name))
        self.photos.setdefault(album.name, []).append(Photo(str(self._next_id), name))
        self._next_id += 1

    def delete_photos(self, album: Album, photos: Iterable[Photo]) -> None:
        if self.fail_delete_photos:
            raise PixstarError("photo deletion failed")
        photo_list = list(photos)
        delete_ids = {photo.id for photo in photo_list}
        self.deleted_photos.extend((album.name, photo.id) for photo in photo_list)
        self.photos[album.name] = [
            photo
            for photo in self.photos.get(album.name, [])
            if photo.id not in delete_ids
        ]


class FakeWatcher:
    """Records start/stop and lets tests fire synthetic file events."""

    def __init__(self, roots: Iterable[Any], callback: Callable[[Path], None]) -> None:
        self.roots = list(roots)
        self.callback = callback
        self.started = False
        self.stopped = False

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True

    def fire(self, path: Path) -> None:
        self.callback(Path(path))


class RecordingWatcherFactory:
    """A watcher factory that exposes the watcher it created."""

    def __init__(self) -> None:
        self.watcher: FakeWatcher | None = None

    def __call__(
        self, roots: Iterable[Any], callback: Callable[[Path], None]
    ) -> FakeWatcher:
        self.watcher = FakeWatcher(roots, callback)
        return self.watcher


@pytest.fixture
def data_dir() -> Path:
    """Directory with recorded Pix-Star HTML fixtures."""

    return DATA_DIR


@pytest.fixture
def valid_config_dict(tmp_path: Path) -> dict:
    """A minimal-but-complete configuration mapping for tests."""

    root = tmp_path / "media"
    root.mkdir()
    state = tmp_path / "state"
    return {
        "pixstar": {},
        "input": {
            "roots": [str(root)],
        },
        "state_dir": str(state),
    }
