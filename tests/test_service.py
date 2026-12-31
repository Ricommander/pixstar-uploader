"""Tests for :mod:`pixstar_uploader.service`."""

from __future__ import annotations

import logging
from pathlib import Path

from conftest import FakeClient, RecordingWatcherFactory
from pixstar_uploader.config import Config
from pixstar_uploader.pixstar import PixstarError
from pixstar_uploader.pixstar.models import Photo
from pixstar_uploader.scanner import ScanError
from pixstar_uploader.service import Service


def _make_config(tmp_path: Path, **overrides: object) -> Config:
    root = tmp_path / "media"
    root.mkdir(exist_ok=True)
    data = {
        "pixstar": {},
        "input": {
            "roots": [str(root)],
            "extensions": [".jpg", ".png"],
        },
        "state_dir": str(tmp_path / "state"),
        "watch": {"settle_seconds": 0, "scan_interval_seconds": 0},
    }
    for key, value in overrides.items():
        section, _, option = key.partition("__")
        if option:
            data[section][option] = value  # type: ignore[index]
        else:
            data[section] = value
    return Config.from_dict(
        data, env={"PIXSTAR_USERNAME": "user", "PIXSTAR_PASSWORD": "secret"}
    )


def _touch(path: Path, size: int = 4) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def test_run_once_scans_and_uploads(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    root = config.input.roots[0]
    _touch(root / "2002" / "Kuba" / "Strand.jpg")
    client = FakeClient()
    service = Service(config, client)

    summary = service.run_once()

    assert summary.uploaded == 1
    assert client.uploaded == [("2002_Kuba", "Strand.jpg")]


def test_run_once_logs_scan_lifecycle_and_totals(tmp_path: Path, caplog) -> None:
    config = _make_config(tmp_path)
    _touch(config.input.roots[0] / "2002" / "Kuba" / "Strand.jpg")
    service = Service(config, FakeClient())

    with caplog.at_level(logging.INFO):
        summary = service.run_once()

    assert summary.uploaded == 1
    assert "full scan started: mode=upload roots=1" in caplog.text
    assert "full scan discovered: local_albums=1 local_files=1" in caplog.text
    assert (
        "uploaded=1 skipped=0 deleted_photos=0 deleted_albums=0 failed=0" in caplog.text
    )
    assert "duration_seconds=" in caplog.text


def test_run_once_is_idempotent(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    root = config.input.roots[0]
    _touch(root / "2002" / "a.jpg")
    client = FakeClient()
    service = Service(config, client)

    first = service.run_once()
    second = service.run_once()

    assert first.uploaded == 1
    assert second.uploaded == 0  # marker prevents re-upload
    assert len(client.uploaded) == 1


def test_run_once_respects_ignore_file(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    root = config.input.roots[0]
    _touch(root / "album" / "keep.jpg")
    _touch(root / "album" / "skip_screenshot.jpg")
    (root / ".pixstarignore").write_text("*screenshot*\n", encoding="utf-8")
    client = FakeClient()
    service = Service(config, client)

    service.run_once()

    assert client.uploaded == [("album", "keep.jpg")]


def test_delete_all_albums(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    client = FakeClient(existing_albums=["2002", "2003"])
    service = Service(config, client)
    # A leftover local marker that must be cleared as well.
    Service(config, client)._state.mark_uploaded("2002", "old.jpg")  # noqa: SLF001

    deleted = service.delete_all_albums()

    assert deleted == 2
    assert client.deleted == [["2002", "2003"]]
    assert client.albums() == []
    assert service._state.uploaded_names("2002") == set()  # noqa: SLF001


def test_process_paths_filters_and_groups(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    root = config.input.roots[0]
    good_a = _touch(root / "2002" / "a.jpg")
    good_b = _touch(root / "2002" / "b.jpg")
    other = _touch(root / "2003" / "c.png")
    wrong_ext = _touch(root / "2002" / "note.txt")
    outside = _touch(tmp_path / "elsewhere" / "x.jpg")
    client = FakeClient()
    service = Service(config, client)

    summary = service.process_paths([good_a, good_b, other, wrong_ext, outside])

    assert summary.uploaded == 3
    assert set(client.uploaded) == {
        ("2002", "a.jpg"),
        ("2002", "b.jpg"),
        ("2003", "c.png"),
    }


def test_mirror_file_event_runs_full_scan_to_detect_rename(tmp_path: Path) -> None:
    config = _make_config(
        tmp_path,
        sync={"mode": "mirror", "dry_run": False},
    )
    root = config.input.roots[0]
    old_path = _touch(root / "album" / "old.jpg")
    client = FakeClient()
    service = Service(config, client)
    service.run_once()

    new_path = old_path.with_name("new.jpg")
    old_path.rename(new_path)
    summary = service.process_paths([new_path])

    assert summary.uploaded == 1
    assert client.uploaded == [("album", "old.jpg"), ("album", "new.jpg")]
    assert [photo.name for photo in client.photos["album"]] == ["new.jpg"]


def test_mirror_skips_scan_when_input_root_is_missing(tmp_path: Path) -> None:
    config = _make_config(tmp_path, sync={"mode": "mirror", "dry_run": False})
    root = config.input.roots[0]
    client = FakeClient(existing_albums=["managed"])
    client.photos["managed"] = [Photo("photo", "keep.jpg")]
    service = Service(config, client)
    service._state.mark_uploaded("managed", "keep.jpg")  # noqa: SLF001
    root.rmdir()

    summary = service.run_once()

    assert summary.failed == 1
    assert client.deleted_photos == []
    assert client.get_album("managed") is not None


def test_mirror_aborts_before_remote_changes_when_scan_fails(
    tmp_path: Path, monkeypatch
) -> None:
    config = _make_config(
        tmp_path,
        sync={"mode": "mirror", "dry_run": False},
    )
    client = FakeClient(existing_albums=["managed"])
    client.photos["managed"] = [Photo("photo", "keep.jpg")]
    service = Service(config, client)

    def fail_scan(*_args, **_kwargs):
        raise ScanError(config.input.roots[0], PermissionError("read failed"))

    monkeypatch.setattr("pixstar_uploader.service.scan_roots", fail_scan)
    summary = service.run_once()

    assert summary.failed == 1
    assert client.deleted == []
    assert client.deleted_photos == []
    assert client.get_album("managed") is not None


def test_flush_pending_waits_for_settle(tmp_path: Path) -> None:
    config = _make_config(tmp_path, watch__settle_seconds=3600)
    root = config.input.roots[0]
    path = _touch(root / "2002" / "a.jpg")
    client = FakeClient()
    service = Service(config, client)

    service._on_file_event(path)  # noqa: SLF001
    # Settle window has not elapsed -> nothing is uploaded yet.
    assert service._flush_pending() is None  # noqa: SLF001
    assert client.uploaded == []

    # Forcing the flush (as on shutdown) uploads immediately.
    summary = service._flush_pending(force=True)  # noqa: SLF001
    assert summary is not None
    assert client.uploaded == [("2002", "a.jpg")]


def test_forced_shutdown_flush_completes_queued_paths(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    path = _touch(config.input.roots[0] / "2002" / "a.jpg")
    client = FakeClient()
    service = Service(config, client)
    service.request_stop()
    service._on_file_event(path)  # noqa: SLF001

    summary = service._flush_pending(force=True)  # noqa: SLF001

    assert summary is not None
    assert client.uploaded == [("2002", "a.jpg")]


def test_run_performs_login_reset_and_initial_scan(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    root = config.input.roots[0]
    _touch(root / "2002" / "a.jpg")
    client = FakeClient(existing_albums=["old_album"])
    factory = RecordingWatcherFactory()
    service = Service(config, client, watcher_factory=factory)

    # Stop immediately so the loop body does not run.
    service.request_stop()
    service.run(reset=True, install_signal_handlers=False)

    assert client.login_calls == 1
    assert client.deleted == [["old_album"]]  # reset deleted existing albums
    assert ("2002", "a.jpg") in client.uploaded  # initial catch-up scan ran
    assert factory.watcher is not None
    assert factory.watcher.started is True
    assert factory.watcher.stopped is True


def test_run_without_events_starts_no_watcher(tmp_path: Path) -> None:
    config = _make_config(tmp_path, watch__use_events=False)
    client = FakeClient()
    factory = RecordingWatcherFactory()
    service = Service(config, client, watcher_factory=factory)

    service.request_stop()
    service.run(install_signal_handlers=False)

    assert factory.watcher is None
    assert client.login_calls == 1


def test_run_recovers_from_transient_pixstar_scan_error(tmp_path: Path, caplog) -> None:
    class FailingClient(FakeClient):
        def albums_by_name(self):
            raise PixstarError("Pix-Star request failed: read timeout")

    config = _make_config(tmp_path)
    _touch(config.input.roots[0] / "2002" / "a.jpg")
    client = FailingClient()
    service = Service(config, client)
    service.request_stop()

    with caplog.at_level(logging.ERROR):
        service.run(install_signal_handlers=False)

    assert client.login_calls == 1
    assert "full scan failed; will retry on the next scan" in caplog.text
