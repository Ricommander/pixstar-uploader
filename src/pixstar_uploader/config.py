"""Configuration loading and validation.

The configuration is expressed as YAML (see ``config.example.yaml``) and parsed
into a set of frozen dataclasses. Parsing is intentionally split into a pure
:func:`Config.from_dict` (no filesystem access, easy to test) and the thin
:func:`load_config` wrapper that reads the YAML file and consults the
environment for Pix-Star credentials.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

#: Environment variables required for Pix-Star authentication.
USERNAME_ENV_VAR = "PIXSTAR_USERNAME"
PASSWORD_ENV_VAR = "PIXSTAR_PASSWORD"

DEFAULT_EXTENSIONS: frozenset[str] = frozenset(
    {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp"}
)


class ConfigError(ValueError):
    """Raised when the configuration is missing or malformed."""


@dataclass(frozen=True)
class PixstarConfig:
    username: str
    password: str
    base_url: str = "https://www.pix-star.com"
    timeout_seconds: int = 60


@dataclass(frozen=True)
class InputConfig:
    roots: tuple[Path, ...]
    ignore_file: str = ".pixstarignore"
    extensions: frozenset[str] = DEFAULT_EXTENSIONS
    min_file_size_kb: int = 0
    root_album_name: str | None = "Unsortiert"
    album_image_limit: int = 3000


@dataclass(frozen=True)
class WatchConfig:
    use_events: bool = True
    scan_interval_seconds: int = 300
    settle_seconds: int = 5


@dataclass(frozen=True)
class SyncConfig:
    mode: str = "upload"
    dry_run: bool = False


@dataclass(frozen=True)
class LoggingConfig:
    level: str = "INFO"
    file: Path | None = None


@dataclass(frozen=True)
class Config:
    pixstar: PixstarConfig
    input: InputConfig
    state_dir: Path
    watch: WatchConfig = field(default_factory=WatchConfig)
    sync: SyncConfig = field(default_factory=SyncConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)

    @classmethod
    def from_dict(
        cls, data: Mapping[str, Any], *, env: Mapping[str, str] | None = None
    ) -> Config:
        """Build and validate a :class:`Config` from a plain mapping."""

        if not isinstance(data, Mapping):
            raise ConfigError("configuration root must be a mapping")
        env = env if env is not None else os.environ

        pixstar = _parse_pixstar(_section(data, "pixstar"), env)
        input_cfg = _parse_input(_section(data, "input"))
        state_dir = Path(_require(data, "state_dir", str))
        watch = _parse_watch(_optional_section(data, "watch"))
        sync = _parse_sync(_optional_section(data, "sync"))
        logging_cfg = _parse_logging(_optional_section(data, "logging"), state_dir)

        _validate_state_dir(state_dir, input_cfg.roots)

        return cls(
            pixstar=pixstar,
            input=input_cfg,
            state_dir=state_dir,
            watch=watch,
            sync=sync,
            logging=logging_cfg,
        )


def load_config(path: str | os.PathLike[str]) -> Config:
    """Load and validate the configuration from a YAML file."""

    config_path = Path(path)
    try:
        raw = config_path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ConfigError(f"configuration file not found: {config_path}") from exc

    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {config_path}: {exc}") from exc

    if data is None:
        raise ConfigError(f"configuration file is empty: {config_path}")

    return Config.from_dict(data)


# --- parsing helpers -------------------------------------------------------


def _section(data: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    value = data.get(name)
    if value is None:
        raise ConfigError(f"missing required section: '{name}'")
    if not isinstance(value, Mapping):
        raise ConfigError(f"section '{name}' must be a mapping")
    return value


def _optional_section(data: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    value = data.get(name)
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ConfigError(f"section '{name}' must be a mapping")
    return value


def _require(data: Mapping[str, Any], key: str, type_: type) -> Any:
    if key not in data or data[key] is None:
        raise ConfigError(f"missing required option: '{key}'")
    value = data[key]
    if not isinstance(value, type_) or isinstance(value, bool) and type_ is not bool:
        raise ConfigError(f"option '{key}' must be of type {type_.__name__}")
    return value


def _get(data: Mapping[str, Any], key: str, type_: type, default: Any) -> Any:
    if key not in data or data[key] is None:
        return default
    value = data[key]
    if not isinstance(value, type_) or isinstance(value, bool) and type_ is not bool:
        raise ConfigError(f"option '{key}' must be of type {type_.__name__}")
    return value


def _parse_pixstar(data: Mapping[str, Any], env: Mapping[str, str]) -> PixstarConfig:
    if "username" in data or "password" in data:
        raise ConfigError(
            "Pix-Star credentials must not be stored in YAML; "
            f"use {USERNAME_ENV_VAR} and {PASSWORD_ENV_VAR} environment variables"
        )
    username = env.get(USERNAME_ENV_VAR, "")
    password = env.get(PASSWORD_ENV_VAR, "")
    if not username:
        raise ConfigError(
            f"no Pix-Star username configured (set {USERNAME_ENV_VAR} environment variable)"
        )
    if not password:
        raise ConfigError(
            f"no Pix-Star password configured (set {PASSWORD_ENV_VAR} environment variable)"
        )
    return PixstarConfig(
        username=username,
        password=password,
        base_url=_get(data, "base_url", str, "https://www.pix-star.com").rstrip("/"),
        timeout_seconds=_get(data, "timeout_seconds", int, 60),
    )


def _parse_input(data: Mapping[str, Any]) -> InputConfig:
    roots_raw = data.get("roots")
    if not isinstance(roots_raw, list) or not roots_raw:
        raise ConfigError("input.roots must be a non-empty list of paths")
    roots = tuple(Path(_as_str(r, "input.roots[]")) for r in roots_raw)

    separator = _get(data, "album_separator", str, "_")
    if separator != "_":
        raise ConfigError("input.album_separator is fixed to '_' and cannot be changed")

    extensions = _parse_extensions(data.get("extensions"))

    root_album_name = data.get("root_album_name", "Unsortiert")
    if root_album_name is not None and not isinstance(root_album_name, str):
        raise ConfigError("input.root_album_name must be a string or null")

    return InputConfig(
        roots=roots,
        ignore_file=_get(data, "ignore_file", str, ".pixstarignore"),
        extensions=extensions,
        min_file_size_kb=_get(data, "min_file_size_kb", int, 0),
        root_album_name=root_album_name,
        album_image_limit=_get(data, "album_image_limit", int, 3000),
    )


def _parse_extensions(value: Any) -> frozenset[str]:
    if value is None:
        return DEFAULT_EXTENSIONS
    if not isinstance(value, list) or not value:
        raise ConfigError("input.extensions must be a non-empty list")
    normalised = set()
    for ext in value:
        ext_str = _as_str(ext, "input.extensions[]").lower().strip()
        if not ext_str.startswith("."):
            ext_str = "." + ext_str
        normalised.add(ext_str)
    return frozenset(normalised)


def _parse_watch(data: Mapping[str, Any]) -> WatchConfig:
    return WatchConfig(
        use_events=_get(data, "use_events", bool, True),
        scan_interval_seconds=_get(data, "scan_interval_seconds", int, 300),
        settle_seconds=_get(data, "settle_seconds", int, 5),
    )


def _parse_sync(data: Mapping[str, Any]) -> SyncConfig:
    mode = _get(data, "mode", str, "upload").lower()
    if mode not in {"upload", "mirror"}:
        raise ConfigError("sync.mode must be either 'upload' or 'mirror'")
    return SyncConfig(
        mode=mode,
        dry_run=_get(data, "dry_run", bool, mode == "mirror"),
    )


def _parse_logging(data: Mapping[str, Any], state_dir: Path) -> LoggingConfig:
    level = _get(data, "level", str, "INFO").upper()
    if getattr(logging, level, None) is None or not isinstance(
        getattr(logging, level), int
    ):
        raise ConfigError(f"logging.level is not a valid level: {level}")
    file_value = data.get("file")
    if file_value is not None and not isinstance(file_value, str):
        raise ConfigError("logging.file must be a string path or null")
    log_file = Path(file_value) if file_value else None
    if log_file is not None:
        if not log_file.is_absolute():
            log_file = state_dir / log_file
        resolved_log = log_file.resolve()
        resolved_state = state_dir.resolve()
        if resolved_log == resolved_state or not resolved_log.is_relative_to(
            resolved_state
        ):
            raise ConfigError("logging.file must be located inside state_dir")
    return LoggingConfig(
        level=level,
        file=log_file,
    )


def _as_str(value: Any, where: str) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"{where} must be a string")
    return value


def _validate_state_dir(state_dir: Path, roots: tuple[Path, ...]) -> None:
    """The state directory must never live inside a (read-only) input root."""

    resolved_state = state_dir.resolve()
    for root in roots:
        resolved_root = root.resolve()
        if (
            state_dir == root
            or state_dir.is_relative_to(root)
            or resolved_state == resolved_root
            or resolved_state.is_relative_to(resolved_root)
        ):
            raise ConfigError(
                f"state_dir ({state_dir}) must not be inside an input root ({root})"
            )
        if root.is_relative_to(state_dir) or resolved_root.is_relative_to(
            resolved_state
        ):
            raise ConfigError(
                f"input root ({root}) must not be inside state_dir ({state_dir})"
            )
