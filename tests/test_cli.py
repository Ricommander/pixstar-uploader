"""Tests for :mod:`pixstar_uploader.cli`."""

from __future__ import annotations

from pathlib import Path

import pytest

from pixstar_uploader import __version__, cli


class FakeService:
    def __init__(self) -> None:
        self.calls: list[object] = []

    def login(self) -> None:
        self.calls.append("login")

    def run(self, *, reset: bool = False) -> None:
        self.calls.append(("run", reset))

    def run_once(self) -> None:
        self.calls.append("run_once")

    def delete_all_albums(self) -> int:
        self.calls.append("delete_all_albums")
        return 0


def _write_config(tmp_path: Path) -> Path:
    root = tmp_path / "media"
    root.mkdir()
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "\n".join(
            [
                "pixstar: {}",
                "input:",
                f"  roots: ['{root.as_posix()}']",
                f"state_dir: '{(tmp_path / 'state').as_posix()}'",
            ]
        ),
        encoding="utf-8",
    )
    return config_file


def test_parser_run_with_reset() -> None:
    args = cli.build_parser().parse_args(
        ["run", "--reset", "--yes", "--config", "c.yaml"]
    )

    assert args.command == "run"
    assert args.reset is True
    assert args.yes is True
    assert args.config == "c.yaml"


def test_parser_scan_defaults() -> None:
    args = cli.build_parser().parse_args(["scan"])

    assert args.command == "scan"
    assert args.config == cli.DEFAULT_CONFIG_PATH


def test_parser_requires_command() -> None:
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args([])


def test_dispatch_run() -> None:
    service = FakeService()
    args = cli.build_parser().parse_args(["run", "--reset", "--yes"])

    assert cli.dispatch(args, service) == 0
    assert service.calls == [("run", True)]


def test_dispatch_run_reset_without_confirmation_is_refused() -> None:
    service = FakeService()
    args = cli.build_parser().parse_args(["run", "--reset"])

    assert cli.dispatch(args, service) == 2
    assert service.calls == []


def test_dispatch_scan() -> None:
    service = FakeService()
    args = cli.build_parser().parse_args(["scan"])

    assert cli.dispatch(args, service) == 0
    assert service.calls == ["login", "run_once"]


def test_dispatch_delete_with_yes() -> None:
    service = FakeService()
    args = cli.build_parser().parse_args(["delete-albums", "--yes"])

    assert cli.dispatch(args, service) == 0
    assert service.calls == ["login", "delete_all_albums"]


def test_dispatch_delete_without_yes_is_refused() -> None:
    service = FakeService()
    args = cli.build_parser().parse_args(["delete-albums"])

    assert cli.dispatch(args, service) == 2
    assert service.calls == []


def test_main_missing_config_returns_2(tmp_path: Path) -> None:
    code = cli.main(["scan", "--config", str(tmp_path / "nope.yaml")])

    assert code == 2


def test_main_runs_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    config_file = _write_config(tmp_path)
    monkeypatch.setenv("PIXSTAR_USERNAME", "user")
    monkeypatch.setenv("PIXSTAR_PASSWORD", "secret")
    service = FakeService()
    monkeypatch.setattr(cli, "_build_service", lambda config: service)
    monkeypatch.setattr(cli, "configure_logging", lambda _config: None)

    with caplog.at_level("INFO", logger="pixstar_uploader"):
        code = cli.main(["scan", "--config", str(config_file)])

    assert code == 0
    assert service.calls == ["login", "run_once"]
    assert f"starting pixstar-uploader version {__version__}" in caplog.text
