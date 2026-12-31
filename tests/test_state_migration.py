"""Tests for one-time migration of legacy upload state."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from deploy.migrate_state import migrate_config, migrate_data


def _legacy_config(path: Path, source: str) -> None:
    path.write_text(
        yaml.safe_dump(
            {
                "pixstar": {"base_url": "https://www.pix-star.com"},
                "input": {"roots": ["/media/storage_media"]},
                "state_dir": source,
                "sync": {"mode": "mirror", "dry_run": False},
                "logging": {"level": "INFO", "file": None},
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )


def test_migrate_config_only_changes_legacy_state_dir(tmp_path: Path) -> None:
    source = "/media/storage_media/other/pixstar-state"
    target = "/opt/pixstar-uploader/.pixstar"
    config = tmp_path / "config.yaml"
    migrated = tmp_path / "migrated.yaml"
    _legacy_config(config, source)

    migrate_config(config, migrated, source, target)

    before = yaml.safe_load(config.read_text(encoding="utf-8"))
    after = yaml.safe_load(migrated.read_text(encoding="utf-8"))
    assert after["state_dir"] == target
    assert {**after, "state_dir": source} == before
    assert after["sync"] == {"mode": "mirror", "dry_run": False}


def test_migrate_config_refuses_unexpected_current_state(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    _legacy_config(config, "/other/state")

    with pytest.raises(ValueError, match="expected legacy state_dir"):
        migrate_config(
            config,
            tmp_path / "migrated.yaml",
            "/legacy/state",
            "/opt/pixstar-uploader/.pixstar",
        )


def test_migrate_data_copies_markers_and_rotated_logs(tmp_path: Path) -> None:
    source = tmp_path / "source-media" / "pixstar-state"
    target = tmp_path / "var-state"
    (source / "logs").mkdir(parents=True)
    (source / "album.json").write_bytes(b'{"uploaded":["a.jpg"]}')
    (source / "logs" / "pixstar-uploader.log.1").write_bytes(b"old log")

    copied = migrate_data(source, target)

    assert copied == 2
    assert (target / "album.json").read_bytes() == b'{"uploaded":["a.jpg"]}'
    assert (target / "logs" / "pixstar-uploader.log.1").read_bytes() == b"old log"
    assert (source / "album.json").exists()


def test_migrate_data_is_idempotent_for_identical_files(tmp_path: Path) -> None:
    source = tmp_path / "legacy"
    target = tmp_path / "state"
    source.mkdir()
    target.mkdir()
    (source / "album.json").write_bytes(b"same")
    (target / "album.json").write_bytes(b"same")

    assert migrate_data(source, target) == 0


def test_migrate_data_rejects_conflicting_destination(tmp_path: Path) -> None:
    source = tmp_path / "legacy"
    target = tmp_path / "state"
    source.mkdir()
    target.mkdir()
    (source / "album.json").write_bytes(b"old")
    (target / "album.json").write_bytes(b"newer")

    with pytest.raises(ValueError, match="conflicting state file"):
        migrate_data(source, target)


def test_migrate_data_rejects_symlinks(tmp_path: Path) -> None:
    source = tmp_path / "legacy"
    target = tmp_path / "state"
    outside = tmp_path / "outside"
    source.mkdir()
    outside.write_bytes(b"data")
    try:
        (source / "link").symlink_to(outside)
    except OSError:
        pytest.skip("symlinks are not available")

    with pytest.raises(ValueError, match="symlink"):
        migrate_data(source, target)


def test_migrate_data_rejects_same_directory(tmp_path: Path) -> None:
    state = tmp_path / "state"
    state.mkdir()

    with pytest.raises(ValueError, match="same directory"):
        migrate_data(state, state)
