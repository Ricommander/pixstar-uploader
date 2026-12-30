"""Tests for :mod:`pixstar_uploader.pixstar.client` with a fake session."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pytest
import requests

from conftest import FakeResponse, FakeSession
from pixstar_uploader.pixstar import PixstarAuthError, PixstarClient, PixstarError
from pixstar_uploader.pixstar.models import Album

BASE = "https://frame.test"


def _logged_in(session: FakeSession) -> PixstarClient:
    session.cookies["XSRF-TOKEN"] = "tok"
    session.add("POST", "/accounts/login/", FakeResponse(url=f"{BASE}/my_pixstar/"))
    client = PixstarClient(BASE, session=session)
    client.login("user", "pass")
    return client


def test_login_success_sends_credentials(caplog) -> None:
    session = FakeSession()
    with caplog.at_level("INFO"):
        client = _logged_in(session)

    assert client.authenticated is True
    _, _, kwargs = session.last_call("POST")
    assert kwargs["data"] == {
        "csrfmiddlewaretoken": "tok",
        "username": "user",
        "password": "pass",
    }
    assert "logged in to Pix-Star" in caplog.text
    assert "user" not in caplog.text


def test_login_without_cookie_raises() -> None:
    session = FakeSession()  # no XSRF-TOKEN cookie
    client = PixstarClient(BASE, session=session)

    with pytest.raises(PixstarAuthError, match="CSRF"):
        client.login("user", "pass")


def test_login_wrong_credentials_raises() -> None:
    session = FakeSession(cookies={"XSRF-TOKEN": "tok"})
    session.add("POST", "/accounts/login/", FakeResponse(url=f"{BASE}/accounts/login/"))
    client = PixstarClient(BASE, session=session)

    with pytest.raises(PixstarAuthError, match="login failed"):
        client.login("user", "bad")
    assert client.authenticated is False


def test_calls_before_login_raise() -> None:
    client = PixstarClient(BASE, session=FakeSession())

    with pytest.raises(PixstarError, match="not logged in"):
        client.albums()


def test_albums(data_dir: Path) -> None:
    session = FakeSession()
    content = (data_dir / "albums_list.html").read_bytes()
    session.add("GET", "/albums/list/", FakeResponse(content=content))
    client = _logged_in(session)

    albums = client.albums()

    assert albums == [Album(id="4342523", name="Test Album")]


def test_albums_by_name(data_dir: Path) -> None:
    session = FakeSession()
    content = (data_dir / "albums_list.html").read_bytes()
    session.add("GET", "/albums/list/", FakeResponse(content=content))
    client = _logged_in(session)

    assert client.albums_by_name() == {"Test Album": Album("4342523", "Test Album")}


def test_get_album(data_dir: Path) -> None:
    session = FakeSession()
    content = (data_dir / "albums_list.html").read_bytes()
    session.add("GET", "/albums/list/", FakeResponse(content=content))
    client = _logged_in(session)

    assert client.get_album("Test Album") == Album("4342523", "Test Album")
    assert client.get_album("Missing") is None


def test_create_album_extracts_id_from_redirect() -> None:
    session = FakeSession()
    session.add(
        "GET",
        "/create/new_album/",
        FakeResponse(url=f"{BASE}/album/web/999/"),
    )
    client = _logged_in(session)

    album = client.create_album("Holidays")

    assert album == Album(id="999", name="Holidays")
    _, _, kwargs = session.last_call("GET")
    assert kwargs["params"]["album_name"] == "Holidays"
    assert kwargs["params"]["csrfmiddlewaretoken"] == "tok"


def test_create_album_falls_back_to_album_list(data_dir: Path) -> None:
    session = FakeSession()
    # Redirect URL carries no id -> client must look the album up by name.
    session.add("GET", "/create/new_album/", FakeResponse(url=f"{BASE}/my_pixstar/"))
    session.add(
        "GET",
        "/albums/list/",
        FakeResponse(content=(data_dir / "albums_list.html").read_bytes()),
    )
    client = _logged_in(session)

    assert client.create_album("Test Album") == Album("4342523", "Test Album")


def test_create_album_failure_raises() -> None:
    session = FakeSession()
    session.add("GET", "/create/new_album/", FakeResponse(url=f"{BASE}/my_pixstar/"))
    session.add("GET", "/albums/list/", FakeResponse(content="<html></html>"))
    client = _logged_in(session)

    with pytest.raises(PixstarError, match="could not create album"):
        client.create_album("Nope")


def test_delete_albums_posts_ids() -> None:
    session = FakeSession()
    session.add("POST", "/delete/album/", FakeResponse())
    client = _logged_in(session)

    client.delete_albums([Album("1", "a"), Album("2", "b")])

    method, url, kwargs = session.last_call("POST")
    assert url == f"{BASE}/delete/album/"
    assert kwargs["data"] == [("web_albums[]", "1"), ("web_albums[]", "2")]
    assert kwargs["headers"]["X-Requested-With"] == "XMLHttpRequest"


def test_delete_albums_empty_makes_no_request() -> None:
    session = FakeSession()
    client = _logged_in(session)
    calls_before = len(session.calls)

    client.delete_albums([])

    assert len(session.calls) == calls_before


def test_album_photos_handles_paging(data_dir: Path) -> None:
    session = FakeSession()
    page_one = (data_dir / "album_web.html").read_bytes()

    def handler(_url: str, kwargs: dict) -> FakeResponse:
        if kwargs["params"]["page"] == 1:
            return FakeResponse(content=page_one)
        return FakeResponse(content="no-more")

    session.add("GET", "/album/web/4342523/", handler)
    client = _logged_in(session)

    photos = client.album_photos(Album("4342523", "Test Album"))

    assert [p.name for p in photos] == [
        "final_dsc1458_122.jpg",
        "_dsc1614_121.jpg",
        "_dsc1613_120.jpg",
        "_dsc1610_119.jpg",
    ]


def test_album_photo_names(data_dir: Path) -> None:
    session = FakeSession()
    page_one = (data_dir / "album_web.html").read_bytes()

    def handler(_url: str, kwargs: dict) -> FakeResponse:
        return FakeResponse(content=page_one if kwargs["params"]["page"] == 1 else "")

    session.add("GET", "/album/web/1/", handler)
    client = _logged_in(session)

    assert "final_dsc1458_122.jpg" in client.album_photo_names(Album("1", "x"))


def test_delete_photos_posts_ids() -> None:
    session = FakeSession()
    session.add("POST", "/delete/album/image/", FakeResponse(content="ok"))
    client = _logged_in(session)

    from pixstar_uploader.pixstar.models import Photo

    client.delete_photos(
        Album("42", "Trips"), [Photo("100", "a.jpg"), Photo("101", "b.jpg")]
    )

    method, url, kwargs = session.last_call("POST")
    assert url == f"{BASE}/delete/album/image/"
    assert kwargs["data"] == {
        "images[]": ["100", "101"],
        "album_id": "42",
        "size": "small",
        "album_type": "web",
    }
    assert kwargs["headers"]["X-Requested-With"] == "XMLHttpRequest"


def test_delete_photos_server_error_raises() -> None:
    session = FakeSession()
    session.add("POST", "/delete/album/image/", FakeResponse(content="error"))
    client = _logged_in(session)

    from pixstar_uploader.pixstar.models import Photo

    with pytest.raises(PixstarError, match="could not delete photos"):
        client.delete_photos(Album("42", "Trips"), [Photo("100", "a.jpg")])


def test_delete_photos_empty_makes_no_request() -> None:
    session = FakeSession()
    client = _logged_in(session)
    calls_before = len(session.calls)

    client.delete_photos(Album("42", "Trips"), [])

    assert len(session.calls) == calls_before


def test_upload_photo_sends_multipart() -> None:
    session = FakeSession()
    session.add("POST", "/album/web/42/", FakeResponse())
    client = _logged_in(session)

    client.upload_photo(Album("42", "x"), BytesIO(b"data"), "pic.jpg", "image/jpeg")

    _, url, kwargs = session.last_call("POST")
    assert url == f"{BASE}/album/web/42/"
    assert kwargs["params"] == {"size": "small"}
    name, _fileobj, mime = kwargs["files"]["image"]
    assert name == "pic.jpg"
    assert mime == "image/jpeg"
    assert kwargs["headers"]["X-Requested-With"] == "XMLHttpRequest"


def test_non_200_raises() -> None:
    session = FakeSession()
    session.add("GET", "/albums/list/", FakeResponse(status_code=500))
    client = _logged_in(session)

    with pytest.raises(PixstarError, match="HTTP 500"):
        client.albums()


def test_request_timeout_is_reported_as_pixstar_error() -> None:
    session = FakeSession()
    session.add(
        "GET",
        "/albums/list/",
        lambda _url, _kwargs: (_ for _ in ()).throw(requests.ReadTimeout("slow")),
    )
    client = _logged_in(session)

    with pytest.raises(PixstarError, match="request failed: slow"):
        client.albums()
