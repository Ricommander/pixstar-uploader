"""HTTP client for the Pix-Star web service.

The network layer is abstracted behind a small ``Session`` protocol (satisfied
by :class:`requests.Session`), so the client can be exercised in tests with a
fake session and the recorded HTML fixtures -- no network required.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Iterable
from typing import IO, Any, Protocol

import requests

from .errors import PixstarAuthError, PixstarError
from .models import Album, Photo
from .parsing import parse_album_photos, parse_albums

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://www.pix-star.com"
_REQUESTED_WITH = {"X-Requested-With": "XMLHttpRequest"}
_ALBUM_ID_RE = re.compile(r"/album/web/(\d+)/")
_MAX_PHOTO_PAGES = 100_000  # guard against a misbehaving server paging forever


class Response(Protocol):
    status_code: int
    url: str
    text: str
    content: bytes


class Session(Protocol):
    cookies: Any

    def get(self, url: str, **kwargs: Any) -> Response: ...

    def post(self, url: str, **kwargs: Any) -> Response: ...


class PixstarClient:
    """Talks to the Pix-Star web API. Call :meth:`login` before anything else."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        *,
        timeout: int = 60,
        session: Session | None = None,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._timeout = timeout
        self._upload_timeout = max(timeout, 300)
        self._session: Session = session if session is not None else requests.Session()
        self._csrf_token: str | None = None

    @property
    def authenticated(self) -> bool:
        return self._csrf_token is not None

    def login(self, username: str, password: str) -> None:
        """Authenticate the session. Raises :class:`PixstarAuthError` on failure."""

        self._get("/", timeout=self._timeout)
        token = self._session.cookies.get("XSRF-TOKEN")
        if not token:
            raise PixstarAuthError("did not receive a CSRF token from Pix-Star")
        self._csrf_token = token

        resp = self._post(
            "/accounts/login/",
            data={
                "csrfmiddlewaretoken": token,
                "username": username,
                "password": password,
            },
            timeout=self._timeout,
        )
        if resp.status_code != 200 or not resp.url.endswith("/my_pixstar/"):
            self._csrf_token = None
            raise PixstarAuthError(
                "Pix-Star login failed; check the username and password"
            )
        logger.info("logged in to Pix-Star")

    def albums(self) -> list[Album]:
        """List all web albums."""

        self._require_auth()
        resp = self._get("/albums/list/", timeout=self._timeout)
        self._check(resp)
        return parse_albums(resp.content)

    def albums_by_name(self) -> dict[str, Album]:
        """All albums keyed by name (last one wins on duplicate names)."""

        return {album.name: album for album in self.albums()}

    def get_album(self, name: str) -> Album | None:
        """Return the album with ``name`` or ``None`` if it does not exist."""

        for album in self.albums():
            if album.name == name:
                return album
        return None

    def create_album(self, name: str) -> Album:
        """Create an album and return it."""

        self._require_auth()
        resp = self._get(
            "/create/new_album/",
            params={"album_name": name, "csrfmiddlewaretoken": self._csrf_token},
            timeout=self._timeout,
        )
        self._check(resp)

        match = _ALBUM_ID_RE.search(resp.url or "")
        if match:
            return Album(id=match.group(1), name=name)

        created = self.get_album(name)
        if created is not None:
            return created
        raise PixstarError(f"could not create album {name!r}")

    def delete_albums(self, albums: Iterable[Album]) -> None:
        """Delete the given albums. A no-op for an empty iterable."""

        album_list = list(albums)
        if not album_list:
            return
        self._require_auth()
        resp = self._post(
            "/delete/album/",
            data=[("web_albums[]", album.id) for album in album_list],
            headers=_REQUESTED_WITH,
            timeout=self._timeout,
        )
        self._check(resp)
        logger.info("deleted %d album(s)", len(album_list))

    def album_photos(self, album: Album) -> list[Photo]:
        """All photos in ``album`` (handles server-side paging)."""

        self._require_auth()
        photos: list[Photo] = []
        for page in range(1, _MAX_PHOTO_PAGES + 1):
            resp = self._get(
                f"/album/web/{album.id}/",
                params={"page": page, "size": "small", "_": int(time.time() * 1000)},
                headers=_REQUESTED_WITH,
                timeout=self._timeout,
            )
            self._check(resp)
            page_photos = parse_album_photos(resp.content)
            if not page_photos:
                break
            photos.extend(page_photos)
        return photos

    def album_photo_names(self, album: Album) -> set[str]:
        """The set of photo filenames already present in ``album``."""

        return {photo.name for photo in self.album_photos(album)}

    def delete_photos(self, album: Album, photos: Iterable[Photo]) -> None:
        """Delete the given photos from an album. Empty input is a no-op."""

        photo_list = list(photos)
        if not photo_list:
            return
        self._require_auth()
        resp = self._post(
            "/delete/album/image/",
            data={
                "images[]": [photo.id for photo in photo_list],
                "album_id": album.id,
                "size": "small",
                "album_type": "web",
            },
            headers=_REQUESTED_WITH,
            timeout=self._timeout,
        )
        self._check(resp)
        if resp.text.strip() == "error":
            raise PixstarError(f"Pix-Star could not delete photos from {album.name!r}")
        logger.info("deleted %d photo(s) from album %r", len(photo_list), album.name)

    def upload_photo(
        self, album: Album, fileobj: IO[bytes], name: str, mime_type: str
    ) -> None:
        """Upload one photo to ``album``."""

        self._require_auth()
        resp = self._post(
            f"/album/web/{album.id}/",
            params={"size": "small"},
            files={"image": (name, fileobj, mime_type)},
            headers=_REQUESTED_WITH,
            timeout=self._upload_timeout,
        )
        self._check(resp)

    # --- internals ---------------------------------------------------------

    def _require_auth(self) -> None:
        if self._csrf_token is None:
            raise PixstarError("client is not logged in; call login() first")

    def _get(self, path: str, **kwargs: Any) -> Response:
        return self._request(self._session.get, path, **kwargs)

    def _post(self, path: str, **kwargs: Any) -> Response:
        return self._request(self._session.post, path, **kwargs)

    def _request(
        self, request: Callable[..., Response], path: str, **kwargs: Any
    ) -> Response:
        try:
            return request(self._url(path), **kwargs)
        except requests.RequestException as exc:
            raise PixstarError(f"Pix-Star request failed: {exc}") from exc

    def _check(self, resp: Response) -> None:
        if resp.status_code != 200:
            raise PixstarError(f"Pix-Star returned HTTP {resp.status_code}")

    def _url(self, path: str) -> str:
        return f"{self._base}{path}"
