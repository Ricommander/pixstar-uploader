"""Safe one-time migration of legacy pixstar-uploader state."""

from __future__ import annotations

import argparse
import filecmp
import os
import shutil
import sys
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pixstar_uploader.config import Config, ConfigError  # noqa: E402

_DUMMY_ENV = {
    "PIXSTAR_USERNAME": "deployment-migration",
    "PIXSTAR_PASSWORD": "deployment-migration",
}


def _load_mapping(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"configuration file not found: {path}") from exc
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid YAML in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("configuration root must be a mapping")
    return data


def _require_absolute(path: str, label: str) -> None:
    parsed = PurePosixPath(path)
    if not path or not parsed.is_absolute() or path == "/" or ".." in parsed.parts:
        raise ValueError(f"{label} must be a safe absolute Linux path")


def migrate_config(
    input_path: Path,
    output_path: Path,
    legacy_state_dir: str,
    target_state_dir: str,
) -> None:
    """Create a validated config that changes only the legacy state location."""

    _require_absolute(legacy_state_dir, "legacy state_dir")
    _require_absolute(target_state_dir, "target state_dir")
    if legacy_state_dir == target_state_dir:
        raise ValueError("legacy and target state directories must differ")
    data = _load_mapping(input_path)
    current = data.get("state_dir")
    if current != legacy_state_dir:
        raise ValueError(
            "active configuration does not contain the expected legacy state_dir: "
            f"{legacy_state_dir}"
        )
    migrated = dict(data)
    migrated["state_dir"] = target_state_dir
    try:
        Config.from_dict(migrated, env=_DUMMY_ENV)
    except ConfigError as exc:
        raise ValueError(f"migrated configuration is invalid: {exc}") from exc
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        yaml.safe_dump(migrated, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def migrate_data(source_dir: Path, target_dir: Path) -> int:
    """Copy regular legacy state files without changing the source tree."""

    if source_dir.is_symlink() or target_dir.is_symlink():
        raise ValueError("state migration source and target must not be symlinks")
    if not source_dir.exists():
        return 0
    if not source_dir.is_dir():
        raise ValueError("legacy state_dir is not a directory")
    source_root = source_dir.resolve()
    target_root = target_dir.resolve()
    if source_root == target_root:
        raise ValueError("state migration source and target are the same directory")
    if source_root.is_relative_to(target_root) or target_root.is_relative_to(
        source_root
    ):
        raise ValueError("state migration directories must not contain one another")

    target_dir.mkdir(parents=True, exist_ok=True)
    copied = 0
    for current, dirnames, filenames in os.walk(source_dir, followlinks=False):
        current_path = Path(current)
        for dirname in dirnames:
            path = current_path / dirname
            if path.is_symlink():
                raise ValueError(f"state migration found a symlink: {path}")
        for filename in filenames:
            source = current_path / filename
            if source.is_symlink():
                raise ValueError(f"state migration found a symlink: {source}")
            if not source.is_file():
                raise ValueError(f"state migration found a non-regular file: {source}")
            relative = source.relative_to(source_dir)
            target = target_dir / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.is_symlink():
                raise ValueError(f"state migration destination is a symlink: {target}")
            if target.exists():
                if not target.is_file():
                    raise ValueError(
                        f"state migration destination is not a file: {target}"
                    )
                if filecmp.cmp(source, target, shallow=False):
                    continue
                raise ValueError(f"conflicting state file at destination: {target}")
            shutil.copy2(source, target)
            copied += 1
    return copied


def main() -> int:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    config_parser = commands.add_parser("migrate-config")
    config_parser.add_argument("input", type=Path)
    config_parser.add_argument("output", type=Path)
    config_parser.add_argument("legacy_state_dir")
    config_parser.add_argument("target_state_dir")
    state_parser = commands.add_parser("read-config-state")
    state_parser.add_argument("config", type=Path)
    data_parser = commands.add_parser("copy-data")
    data_parser.add_argument("source", type=Path)
    data_parser.add_argument("target", type=Path)
    args = parser.parse_args()

    try:
        if args.command == "migrate-config":
            migrate_config(
                args.input,
                args.output,
                args.legacy_state_dir,
                args.target_state_dir,
            )
        elif args.command == "read-config-state":
            data = _load_mapping(args.config)
            state_dir = data.get("state_dir")
            if not isinstance(state_dir, str):
                raise ValueError("configuration state_dir is missing or invalid")
            print(state_dir)
        else:
            copied = migrate_data(args.source, args.target)
            print(f"copied {copied} legacy state file(s)")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
