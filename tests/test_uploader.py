"""Tests for :mod:`pixstar_uploader.uploader`."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from conftest import FakeClient
from pixstar_uploader.models import AlbumBatch
from pixstar_uploader.pixstar.models import Album, Photo
from pixstar_uploader.state import ManifestStore
from pixstar_uploader.uploader import Uploader


def _batch(folder: Path, album: str, names: list[str], root: Path) -> AlbumBatch:
    folder.mkdir(parents=True, exist_ok=True)
    files = []
    for name in names:
        path = folder / name
        path.write_bytes(b"data")
        files.append(path)
    return AlbumBatch(
        album_name=album, source_folder=folder, root=root, files=tuple(files)
    )


def test_uploads_new_files_and_creates_album(tmp_path: Path) -> None:
    client = FakeClient()
    state = ManifestStore(tmp_path / "state")
    uploader = Uploader(client, state)
    batch = _batch(tmp_path / "media" / "2002", "2002", ["a.jpg", "b.jpg"], tmp_path)

    summary = uploader.sync([batch])

    assert summary.uploaded == 2
    assert client.created == ["2002"]
    assert set(client.uploaded) == {("2002", "a.jpg"), ("2002", "b.jpg")}
    assert state.uploaded_names("2002") == {"a.jpg", "b.jpg"}


def test_existing_album_is_reused(tmp_path: Path) -> None:
    client = FakeClient(existing_albums=["2002"])
    state = ManifestStore(tmp_path / "state")
    uploader = Uploader(client, state)
    batch = _batch(tmp_path / "media" / "2002", "2002", ["a.jpg"], tmp_path)

    uploader.sync([batch])

    assert client.created == []
    assert client.uploaded == [("2002", "a.jpg")]


def test_already_uploaded_files_are_skipped(tmp_path: Path) -> None:
    client = FakeClient()
    state = ManifestStore(tmp_path / "state")
    state.mark_uploaded("2002", "a.jpg")
    uploader = Uploader(client, state)
    batch = _batch(tmp_path / "media" / "2002", "2002", ["a.jpg", "b.jpg"], tmp_path)

    summary = uploader.sync([batch])

    assert summary.uploaded == 1
    assert summary.skipped == 1
    assert client.uploaded == [("2002", "b.jpg")]


def test_fully_uploaded_batch_creates_no_album(tmp_path: Path) -> None:
    client = FakeClient()
    state = ManifestStore(tmp_path / "state")
    state.mark_many_uploaded("2002", ["a.jpg", "b.jpg"])
    uploader = Uploader(client, state)
    batch = _batch(tmp_path / "media" / "2002", "2002", ["a.jpg", "b.jpg"], tmp_path)

    summary = uploader.sync([batch])

    assert summary.uploaded == 0
    assert summary.skipped == 2
    assert client.created == []  # no network album creation when nothing is pending


def test_failed_upload_is_not_marked_and_others_continue(tmp_path: Path) -> None:
    client = FakeClient(fail_uploads=["b.jpg"])
    state = ManifestStore(tmp_path / "state")
    uploader = Uploader(client, state)
    batch = _batch(
        tmp_path / "media" / "2002", "2002", ["a.jpg", "b.jpg", "c.jpg"], tmp_path
    )

    summary = uploader.sync([batch])

    assert summary.uploaded == 2
    assert summary.failed == 1
    # The failed file stays out of the manifest so it is retried next time.
    assert state.uploaded_names("2002") == {"a.jpg", "c.jpg"}


def test_marker_write_failure_is_reported_and_other_files_continue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    client = FakeClient()
    state = ManifestStore(tmp_path / "state")
    uploader = Uploader(client, state)
    batch = _batch(
        tmp_path / "media" / "2002",
        "2002",
        ["a.jpg", "b.jpg"],
        tmp_path,
    )
    mark_uploaded = state.mark_uploaded
    attempts = 0

    def fail_first_marker(*args, **kwargs) -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OSError("state directory is full")
        mark_uploaded(*args, **kwargs)

    monkeypatch.setattr(state, "mark_uploaded", fail_first_marker)

    with caplog.at_level(logging.ERROR):
        summary = uploader.sync([batch])

    assert summary.uploaded == 1
    assert summary.failed == 1
    assert client.uploaded == [("2002", "a.jpg"), ("2002", "b.jpg")]
    assert state.uploaded_names("2002") == {"b.jpg"}
    assert "could not record upload marker" in caplog.text


def test_album_creation_failure_fails_whole_batch(tmp_path: Path) -> None:
    client = FakeClient(fail_create=["2002"])
    state = ManifestStore(tmp_path / "state")
    uploader = Uploader(client, state)
    batch = _batch(tmp_path / "media" / "2002", "2002", ["a.jpg", "b.jpg"], tmp_path)

    summary = uploader.sync([batch])

    assert summary.uploaded == 0
    assert summary.failed == 2
    assert client.uploaded == []
    assert state.uploaded_names("2002") == set()


def test_limit_exceeded_warns_but_uploads(tmp_path: Path, caplog) -> None:
    client = FakeClient()
    state = ManifestStore(tmp_path / "state")
    uploader = Uploader(client, state, album_image_limit=2)
    batch = _batch(
        tmp_path / "media" / "big", "big", ["a.jpg", "b.jpg", "c.jpg"], tmp_path
    )

    with caplog.at_level(logging.WARNING):
        summary = uploader.sync([batch])

    assert summary.uploaded == 3
    assert any(
        "exceeding the Pix-Star album limit" in r.message for r in caplog.records
    )


def test_multiple_batches_share_single_album_index(tmp_path: Path) -> None:
    client = FakeClient()
    state = ManifestStore(tmp_path / "state")
    uploader = Uploader(client, state)
    batch_a = _batch(tmp_path / "m" / "2002", "2002", ["a.jpg"], tmp_path)
    batch_b = _batch(tmp_path / "m" / "2003", "2003", ["b.jpg"], tmp_path)

    summary = uploader.sync([batch_a, batch_b])

    assert summary.uploaded == 2
    assert sorted(client.created) == ["2002", "2003"]


def test_empty_sync_returns_empty_summary(tmp_path: Path) -> None:
    client = FakeClient()
    state = ManifestStore(tmp_path / "state")
    uploader = Uploader(client, state)

    summary = uploader.sync([])

    assert summary.results == []
    assert summary.uploaded == 0


def test_mirror_moves_and_renames_tracked_photo(tmp_path: Path) -> None:
    client = FakeClient(existing_albums=["old_album"])
    client.photos["old_album"] = [Photo("photo-old", "old.jpg")]
    state = ManifestStore(tmp_path / "state")
    old_path = tmp_path / "media" / "old_album" / "old.jpg"
    old_path.parent.mkdir(parents=True)
    old_path.write_bytes(b"same image")
    state.mark_uploaded(
        "old_album",
        old_path.name,
        source_folder=old_path.parent,
        source_path=old_path,
        sha256="old-hash",
        remote_id="photo-old",
    )
    new_root = tmp_path / "media"
    new_batch = _batch(new_root / "new_album", "new_album", ["renamed.jpg"], new_root)
    new_batch.files[0].write_bytes(b"same image")
    uploader = Uploader(client, state)

    summary = uploader.sync([new_batch], mirror=True)

    assert summary.uploaded == 1
    assert client.uploaded == [("new_album", "renamed.jpg")]
    assert client.deleted == [["old_album"]]
    assert client.get_album("old_album") is None
    assert client.get_album("new_album") is not None
    assert [
        photo.name for photo in client.album_photos(client.get_album("new_album"))
    ] == ["renamed.jpg"]


def test_mirror_replaces_changed_file_contents(tmp_path: Path) -> None:
    client = FakeClient(existing_albums=["album"])
    client.photos["album"] = [Photo("photo-old", "same.jpg")]
    state = ManifestStore(tmp_path / "state")
    folder = tmp_path / "media" / "album"
    source = folder / "same.jpg"
    source.parent.mkdir(parents=True)
    state.mark_uploaded(
        "album",
        source.name,
        source_folder=folder,
        source_path=source,
        sha256="old-content-hash",
        remote_id="photo-old",
    )

    batch = _batch(folder, "album", [source.name], tmp_path / "media")
    source.write_bytes(b"new content")
    summary = Uploader(client, state).sync([batch], mirror=True)

    assert summary.uploaded == 1
    assert client.deleted_photos == [("album", "photo-old")]
    assert [photo.name for photo in client.album_photos(Album("0", "album"))] == [
        "same.jpg"
    ]
    assert state.tracked_files("album")[0].sha256 != "old-content-hash"


def test_mirror_marker_verification_failure_preserves_remote_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    client = FakeClient(existing_albums=["album"])
    client.photos["album"] = [Photo("photo-old", "old.jpg")]
    state = ManifestStore(tmp_path / "state")
    batch = _batch(
        tmp_path / "media" / "album",
        "album",
        ["new.jpg"],
        tmp_path / "media",
    )
    mark_uploaded = state.mark_uploaded
    calls = 0

    def fail_verification_marker(*args, **kwargs) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("marker verification failed")
        mark_uploaded(*args, **kwargs)

    monkeypatch.setattr(state, "mark_uploaded", fail_verification_marker)

    with caplog.at_level(logging.ERROR):
        summary = Uploader(client, state).sync([batch], mirror=True)

    assert summary.uploaded == 1
    assert summary.failed == 1
    assert summary.deleted_photos == 0
    assert client.photos["album"] == [
        Photo("photo-old", "old.jpg"),
        Photo("1000", "new.jpg"),
    ]
    assert "could not record verified upload marker" in caplog.text


def test_mirror_deletes_remote_albums_absent_from_local_sources(
    tmp_path: Path,
) -> None:
    client = FakeClient(existing_albums=["managed", "manual"])
    client.photos["managed"] = [Photo("managed-photo", "gone.jpg")]
    client.photos["manual"] = [Photo("manual-photo", "keep.jpg")]
    state = ManifestStore(tmp_path / "state")
    state.mark_uploaded(
        "managed", "gone.jpg", source_folder=tmp_path / "media" / "managed"
    )

    summary = Uploader(client, state).sync([], mirror=True)

    assert summary.deleted_albums == 2
    assert client.get_album("managed") is None
    assert client.get_album("manual") is None
    assert client.deleted == [["managed"], ["manual"]]
    assert state.tracked_albums() == set()


def test_mirror_dry_run_does_not_upload_delete_or_change_state(
    tmp_path: Path, caplog
) -> None:
    client = FakeClient()
    state = ManifestStore(tmp_path / "state")
    batch = _batch(tmp_path / "media" / "album", "album", ["new.jpg"], tmp_path)
    uploader = Uploader(client, state)

    with caplog.at_level(logging.INFO):
        summary = uploader.sync([batch], mirror=True, dry_run=True)

    assert summary.uploaded == 0
    assert client.uploaded == []
    assert client.created == []
    assert state.tracked_albums() == set()
    assert "would upload" in caplog.text
    assert "would clear missing managed album marker" not in caplog.text


def test_mirror_replaces_untracked_remote_photo_with_desired_filename(
    tmp_path: Path,
) -> None:
    client = FakeClient(existing_albums=["album"])
    client.photos["album"] = [Photo("manual-photo", "same.jpg")]
    state = ManifestStore(tmp_path / "state")
    batch = _batch(tmp_path / "media" / "album", "album", ["same.jpg"], tmp_path)

    summary = Uploader(client, state).sync([batch], mirror=True)

    assert summary.failed == 0
    assert summary.uploaded == 1
    assert summary.deleted_photos == 1
    assert client.uploaded == [("album", "same.jpg")]
    assert client.deleted_photos == [("album", "manual-photo")]
    assert len(client.photos["album"]) == 1
    assert client.photos["album"][0].name == "same.jpg"


def test_mirror_deletes_remote_album_with_stale_tracked_photo_id(
    tmp_path: Path,
) -> None:
    client = FakeClient(existing_albums=["album"])
    client.photos["album"] = [Photo("manual-photo", "same.jpg")]
    state = ManifestStore(tmp_path / "state")
    state.mark_uploaded(
        "album",
        "same.jpg",
        source_folder=tmp_path / "media" / "album",
        source_path=tmp_path / "media" / "album" / "same.jpg",
        sha256="old-hash",
        remote_id="deleted-photo-id",
    )

    summary = Uploader(client, state).sync([], mirror=True)

    assert summary.failed == 0
    assert client.deleted == [["album"]]
    assert client.get_album("album") is None


def test_mirror_dry_run_reports_but_does_not_delete_remote_only_album(
    tmp_path: Path, caplog
) -> None:
    client = FakeClient(existing_albums=["manual"])
    client.photos["manual"] = [Photo("manual-photo", "keep.jpg")]
    uploader = Uploader(client, ManifestStore(tmp_path / "state"))

    with caplog.at_level(logging.INFO):
        summary = uploader.sync([], mirror=True, dry_run=True)

    assert summary.failed == 0
    assert "mirror plan:" in caplog.text
    assert "albums_to_delete=1" in caplog.text
    assert client.deleted == []
    assert client.get_album("manual") is not None
    assert (
        "would delete Pix-Star album absent from local sources 'manual'" in caplog.text
    )


def test_mirror_deletes_remote_only_empty_album(tmp_path: Path) -> None:
    client = FakeClient(existing_albums=["empty-manual"])
    uploader = Uploader(client, ManifestStore(tmp_path / "state"))

    summary = uploader.sync([], mirror=True)

    assert summary.deleted_albums == 1
    assert client.deleted == [["empty-manual"]]
    assert client.get_album("empty-manual") is None


def test_mirror_skips_deletions_when_source_file_cannot_be_read(
    tmp_path: Path, monkeypatch
) -> None:
    client = FakeClient(existing_albums=["album"])
    client.photos["album"] = [Photo("photo-id", "a.jpg")]
    state = ManifestStore(tmp_path / "state")
    batch = _batch(tmp_path / "media" / "album", "album", ["a.jpg"], tmp_path)
    state.mark_uploaded(
        "album",
        "a.jpg",
        source_folder=batch.source_folder,
        source_path=batch.files[0],
        sha256="old-hash",
        remote_id="photo-id",
    )

    def unreadable(_path: Path) -> str:
        raise OSError("source temporarily unavailable")

    monkeypatch.setattr("pixstar_uploader.uploader._file_sha256", unreadable)
    summary = Uploader(client, state).sync([batch], mirror=True)

    assert summary.failed == 1
    assert client.deleted_photos == []
    assert client.photos["album"] == [Photo("photo-id", "a.jpg")]
    assert state.tracked_files("album")[0].remote_id == "photo-id"


def test_mirror_stop_finishes_current_upload_without_deleting_remote_content(
    tmp_path: Path,
) -> None:
    client = FakeClient(existing_albums=["album"])
    client.photos["album"] = [Photo("stale-id", "stale.jpg")]
    batch = _batch(
        tmp_path / "media" / "album", "album", ["new.jpg"], tmp_path / "media"
    )
    stop = False
    upload = client.upload_photo

    def upload_then_stop(album, fileobj, name, mime_type) -> None:
        nonlocal stop
        upload(album, fileobj, name, mime_type)
        stop = True

    client.upload_photo = upload_then_stop
    summary = Uploader(client, ManifestStore(tmp_path / "state")).sync(
        [batch], mirror=True, should_stop=lambda: stop
    )

    assert summary.uploaded == 1
    assert client.deleted_photos == []
    assert client.photos["album"] == [
        Photo("stale-id", "stale.jpg"),
        Photo("1000", "new.jpg"),
    ]


def test_mirror_continues_other_albums_when_one_source_file_is_unreadable(
    tmp_path: Path, monkeypatch
) -> None:
    client = FakeClient(existing_albums=["partial", "healthy", "orphan"])
    client.photos["partial"] = [
        Photo("unreadable-id", "bad.jpg"),
        Photo("stale-id", "stale.jpg"),
    ]
    client.photos["healthy"] = [Photo("healthy-stale-id", "gone.jpg")]
    client.photos["orphan"] = [Photo("orphan-id", "orphan.jpg")]
    state = ManifestStore(tmp_path / "state")
    partial_folder = tmp_path / "media" / "partial"
    state.mark_uploaded(
        "partial",
        "bad.jpg",
        source_folder=partial_folder,
        source_path=partial_folder / "bad.jpg",
        sha256="bad-hash",
        remote_id="unreadable-id",
    )
    state.mark_uploaded(
        "partial",
        "stale.jpg",
        source_folder=partial_folder,
        source_path=partial_folder / "stale.jpg",
        sha256="stale-hash",
        remote_id="stale-id",
    )
    partial_batch = _batch(
        partial_folder, "partial", ["bad.jpg", "good.jpg"], tmp_path / "media"
    )
    healthy_batch = _batch(
        tmp_path / "media" / "healthy",
        "healthy",
        ["new.jpg"],
        tmp_path / "media",
    )

    def selectively_unreadable(path: Path) -> str:
        if path.name == "bad.jpg":
            raise OSError("temporary read failure")
        return "readable-file-hash"

    monkeypatch.setattr(
        "pixstar_uploader.uploader._file_sha256", selectively_unreadable
    )
    summary = Uploader(client, state).sync([partial_batch, healthy_batch], mirror=True)

    assert summary.failed == 1
    assert summary.uploaded == 2
    assert client.uploaded == [
        ("healthy", "new.jpg"),
        ("partial", "good.jpg"),
    ]
    assert [photo.id for photo in client.photos["partial"][:2]] == [
        "unreadable-id",
        "stale-id",
    ]
    assert client.photos["partial"][2].name == "good.jpg"
    assert client.deleted_photos == [("healthy", "healthy-stale-id")]
    assert client.deleted == [["orphan"]]
    assert client.get_album("orphan") is None


def test_mirror_is_idempotent_after_remote_id_is_recorded(tmp_path: Path) -> None:
    client = FakeClient()
    state = ManifestStore(tmp_path / "state")
    batch = _batch(tmp_path / "media" / "album", "album", ["a.jpg"], tmp_path)
    uploader = Uploader(client, state)

    first = uploader.sync([batch], mirror=True)
    second = uploader.sync([batch], mirror=True)

    assert first.uploaded == 1
    assert second.uploaded == 0
    assert second.skipped == 1
    assert client.uploaded == [("album", "a.jpg")]
    assert client.deleted_photos == []


def test_mirror_migrates_legacy_marker_and_replaces_photo(tmp_path: Path) -> None:
    client = FakeClient(existing_albums=["album"])
    client.photos["album"] = [Photo("legacy-photo", "a.jpg")]
    state = ManifestStore(tmp_path / "state")
    folder = tmp_path / "media" / "album"
    batch = _batch(folder, "album", ["a.jpg"], tmp_path / "media")
    state.mark_uploaded("album", "a.jpg", source_folder=folder)

    summary = Uploader(client, state).sync([batch], mirror=True)

    assert summary.uploaded == 1
    assert client.deleted_photos == [("album", "legacy-photo")]
    tracked = state.tracked_files("album")
    assert len(tracked) == 1
    assert tracked[0].sha256 is not None


def test_mirror_dry_run_does_not_update_legacy_remote_id(tmp_path: Path) -> None:
    client = FakeClient(existing_albums=["album"])
    client.photos["album"] = [Photo("photo-1", "a.jpg")]
    state = ManifestStore(tmp_path / "state")
    batch = _batch(tmp_path / "media" / "album", "album", ["a.jpg"], tmp_path)
    state.mark_uploaded("album", "a.jpg", source_folder=batch.source_folder)

    Uploader(client, state).sync([batch], mirror=True, dry_run=True)

    assert state.tracked_files("album")[0].remote_id is None
    assert client.uploaded == []
    assert client.deleted_photos == []


def test_mirror_retries_stale_photo_deletion_after_partial_failure(
    tmp_path: Path,
) -> None:
    client = FakeClient(existing_albums=["album"], fail_delete_photos=True)
    client.photos["album"] = [Photo("old-photo", "a.jpg")]
    state = ManifestStore(tmp_path / "state")
    folder = tmp_path / "media" / "album"
    batch = _batch(folder, "album", ["a.jpg"], tmp_path / "media")
    state.mark_uploaded(
        "album",
        "a.jpg",
        source_folder=folder,
        source_path=batch.files[0],
        sha256="old-hash",
        remote_id="old-photo",
    )
    uploader = Uploader(client, state)

    first = uploader.sync([batch], mirror=True)
    assert first.failed == 1
    assert len(state.tracked_files("album")) == 2

    client.fail_delete_photos = False
    second = uploader.sync([batch], mirror=True)

    assert second.failed == 0
    assert second.uploaded == 0
    assert len(state.tracked_files("album")) == 1
    assert len(client.photos["album"]) == 1
    assert client.photos["album"][0].id != "old-photo"


def test_mirror_cleans_changed_and_removed_files_in_same_album(
    tmp_path: Path,
) -> None:
    client = FakeClient(existing_albums=["album"])
    client.photos["album"] = [Photo("changed-old", "a.jpg"), Photo("removed", "z.jpg")]
    state = ManifestStore(tmp_path / "state")
    folder = tmp_path / "media" / "album"
    batch = _batch(folder, "album", ["a.jpg"], tmp_path / "media")
    state.mark_uploaded(
        "album",
        "a.jpg",
        source_folder=folder,
        source_path=folder / "a.jpg",
        sha256="old-content",
        remote_id="changed-old",
    )
    state.mark_uploaded(
        "album",
        "z.jpg",
        source_folder=folder,
        source_path=folder / "z.jpg",
        sha256="removed-content",
        remote_id="removed",
    )

    summary = Uploader(client, state).sync([batch], mirror=True)

    assert summary.uploaded == 1
    assert {photo.name for photo in client.photos["album"]} == {"a.jpg"}
    assert {photo.id for photo in client.photos["album"]}.isdisjoint(
        {"changed-old", "removed"}
    )
    assert [record.name for record in state.tracked_files("album")] == ["a.jpg"]
