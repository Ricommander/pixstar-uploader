"""Tests for deployment package and systemd unit helpers."""

from __future__ import annotations

import io
import tarfile
from pathlib import Path

import pytest
from deploy.deploy_archive import DeployArchiveError, inspect_archive
from deploy.render_service import render_service


def _write_config(path: Path, root: Path, state: Path) -> None:
    path.write_text(
        "\n".join(
            [
                "pixstar: {}",
                "input:",
                f"  roots: ['{root.as_posix()}']",
                f"state_dir: '{state.as_posix()}'",
            ]
        ),
        encoding="utf-8",
    )


def _archive(path: Path, members: dict[str, bytes]) -> None:
    with tarfile.open(path, "w:gz") as archive:
        for name, content in members.items():
            item = tarfile.TarInfo(name)
            item.size = len(content)
            archive.addfile(item, io.BytesIO(content))


def _valid_members() -> dict[str, bytes]:
    return {
        "config.yaml": b"pixstar: {}\ninput:\n  roots: [/srv/media]\nstate_dir: /opt/pixstar-uploader/.pixstar\n",
        "pyproject.toml": b"[build-system]\n",
        "README.md": b"# pixstar\n",
        "deployment.json": (
            b'{"state_dir":"/opt/pixstar-uploader/.pixstar","input_roots":["/srv/media"]}'
        ),
        "pixstar-uploader.service": b"[Service]\n",
        "src/pixstar_uploader/__init__.py": b'__version__ = "1.2.3"\n',
        "src/pixstar_uploader/py.typed": b"",
    }


def test_render_service_uses_configured_paths(tmp_path: Path) -> None:
    root = Path("/srv/source media")
    state = Path("/opt/pixstar-uploader/.pixstar")
    config_path = tmp_path / "config.yaml"
    _write_config(config_path, root, state)
    template = tmp_path / "pixstar-uploader.service"
    template.write_text(
        "ReadOnlyPaths=@INPUT_ROOTS@\nReadWritePaths=@STATE_DIR@\n",
        encoding="utf-8",
    )

    unit, metadata = render_service(template, config_path)

    assert "@INPUT_ROOTS@" not in unit
    assert "@STATE_DIR@" not in unit
    assert f'"{root.as_posix()}"' in unit
    assert f'"{state.as_posix()}"' in unit
    assert metadata == {
        "input_roots": [root.as_posix()],
        "state_dir": state.as_posix(),
    }


def test_render_service_rejects_state_inside_input(tmp_path: Path) -> None:
    root = Path("/srv/media")
    config_path = tmp_path / "config.yaml"
    _write_config(config_path, root, root / "state")
    template = tmp_path / "pixstar-uploader.service"
    template.write_text(
        "ReadOnlyPaths=@INPUT_ROOTS@\nReadWritePaths=@STATE_DIR@\n",
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError,
        match=r"must not be inside.*opt/pixstar-uploader/\.pixstar",
    ):
        render_service(template, config_path)


def test_deploy_archive_accepts_expected_runtime_payload(tmp_path: Path) -> None:
    archive = tmp_path / "release.tar.gz"
    members = _valid_members()
    _archive(archive, members)

    assert set(inspect_archive(archive)) == set(members)


def test_deploy_archive_rejects_unexpected_files(tmp_path: Path) -> None:
    archive = tmp_path / "release.tar.gz"
    members = _valid_members()
    members["secrets.env"] = b"PIXSTAR_PASSWORD=secret\n"
    _archive(archive, members)

    with pytest.raises(DeployArchiveError, match="unexpected package file"):
        inspect_archive(archive)


def test_deploy_archive_rejects_traversal(tmp_path: Path) -> None:
    archive = tmp_path / "release.tar.gz"
    members = _valid_members()
    members["../escape.py"] = b"bad\n"
    _archive(archive, members)

    with pytest.raises(DeployArchiveError, match="unsafe archive path"):
        inspect_archive(archive)
