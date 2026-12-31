"""Render the systemd unit and deployment metadata from local configuration."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pixstar_uploader.config import Config, ConfigError  # noqa: E402

_DUMMY_ENV = {
    "PIXSTAR_USERNAME": "deployment-validation",
    "PIXSTAR_PASSWORD": "deployment-validation",
}


def _systemd_quote(path: str) -> str:
    if "\0" in path or "\n" in path or "\r" in path:
        raise ValueError("deployment paths must not contain control characters")
    return json.dumps(path, ensure_ascii=True)


def _load_config(path: Path) -> Config:
    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"configuration file not found: {path}") from exc
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid YAML in {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError("configuration root must be a mapping")
    try:
        return Config.from_dict(raw, env=_DUMMY_ENV)
    except ConfigError as exc:
        message = str(exc)
        if "state_dir" in message and "input root" in message:
            message += (
                "; choose a separate state_dir such as "
                "/opt/pixstar-uploader/.pixstar"
            )
        raise ValueError(message) from exc


def render_service(template_path: Path, config_path: Path) -> tuple[str, dict]:
    """Return a rendered unit and the normalized paths used for deployment."""

    config = _load_config(config_path)
    roots = [root.as_posix() for root in config.input.roots]
    state_dir = config.state_dir.as_posix()
    if any(not root.startswith("/") for root in roots) or not state_dir.startswith("/"):
        raise ValueError("deployed input and state paths must be absolute Linux paths")
    template = template_path.read_text(encoding="utf-8")
    if "@INPUT_ROOTS@" not in template or "@STATE_DIR@" not in template:
        raise ValueError("service template is missing required path placeholders")
    unit = template.replace(
        "@INPUT_ROOTS@", " ".join(_systemd_quote(root) for root in roots)
    ).replace("@STATE_DIR@", _systemd_quote(state_dir))
    return unit, {"input_roots": roots, "state_dir": state_dir}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--template", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--service-output", type=Path)
    parser.add_argument("--metadata-output", type=Path)
    parser.add_argument("--validate-only", action="store_true")
    args = parser.parse_args()

    try:
        unit, metadata = render_service(args.template, args.config)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if args.validate_only:
        return 0
    if args.service_output is None or args.metadata_output is None:
        parser.error(
            "--service-output and --metadata-output are required unless "
            "--validate-only is used"
        )
    args.service_output.write_text(unit, encoding="utf-8")
    args.metadata_output.write_text(
        json.dumps(metadata, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
