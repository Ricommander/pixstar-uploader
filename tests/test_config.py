"""Tests for :mod:`pixstar_uploader.config`."""

from __future__ import annotations

from pathlib import Path

import pytest

from pixstar_uploader.config import (
    DEFAULT_EXTENSIONS,
    PASSWORD_ENV_VAR,
    USERNAME_ENV_VAR,
    Config,
    ConfigError,
    load_config,
)

TEST_ENV = {USERNAME_ENV_VAR: "user", PASSWORD_ENV_VAR: "secret"}


def test_from_dict_minimal_applies_defaults(valid_config_dict: dict) -> None:
    config = Config.from_dict(valid_config_dict, env=TEST_ENV)

    assert config.pixstar.username == "user"
    assert config.pixstar.password == "secret"
    assert config.pixstar.base_url == "https://www.pix-star.com"
    assert config.input.extensions == DEFAULT_EXTENSIONS
    assert config.input.album_image_limit == 3000
    assert config.input.root_album_name == "Unsorted"
    assert config.watch.use_events is True
    assert config.watch.scan_interval_seconds == 300
    assert config.sync.mode == "upload"
    assert config.sync.dry_run is False
    assert config.logging.level == "INFO"
    assert config.logging.file is None
    assert config.logging.max_bytes == 5 * 1024 * 1024
    assert config.logging.backup_count == 5


def test_password_falls_back_to_environment(valid_config_dict: dict) -> None:
    config = Config.from_dict(
        valid_config_dict,
        env={USERNAME_ENV_VAR: "user", PASSWORD_ENV_VAR: "from-env"},
    )

    assert config.pixstar.password == "from-env"


def test_yaml_credentials_are_rejected(valid_config_dict: dict) -> None:
    valid_config_dict["pixstar"].update(
        {"username": "yaml-user", "password": "yaml-password"}
    )

    with pytest.raises(ConfigError, match="must not be stored in YAML"):
        Config.from_dict(valid_config_dict, env=TEST_ENV)


def test_missing_password_raises(valid_config_dict: dict) -> None:
    with pytest.raises(ConfigError, match="password"):
        Config.from_dict(valid_config_dict, env={USERNAME_ENV_VAR: "user"})


def test_missing_username_raises(valid_config_dict: dict) -> None:
    with pytest.raises(ConfigError, match="username"):
        Config.from_dict(valid_config_dict, env={PASSWORD_ENV_VAR: "secret"})


def test_base_url_trailing_slash_is_stripped(valid_config_dict: dict) -> None:
    valid_config_dict["pixstar"]["base_url"] = "https://example.test/"

    config = Config.from_dict(valid_config_dict, env=TEST_ENV)

    assert config.pixstar.base_url == "https://example.test"


def test_extensions_are_normalised(valid_config_dict: dict) -> None:
    valid_config_dict["input"]["extensions"] = ["JPG", ".PnG", "tiff"]

    config = Config.from_dict(valid_config_dict, env=TEST_ENV)

    assert config.input.extensions == frozenset({".jpg", ".png", ".tiff"})


def test_root_album_name_can_be_null(valid_config_dict: dict) -> None:
    valid_config_dict["input"]["root_album_name"] = None

    config = Config.from_dict(valid_config_dict, env=TEST_ENV)

    assert config.input.root_album_name is None


@pytest.mark.parametrize(
    ("section", "option", "value"),
    [
        ("pixstar", "base_url", ""),
        ("pixstar", "base_url", "pix-star.test"),
        ("input", "ignore_file", ""),
        ("input", "root_album_name", " "),
        ("input", "roots", [""]),
        ("", "state_dir", ""),
    ],
)
def test_invalid_empty_or_malformed_paths_raise(
    valid_config_dict: dict, section: str, option: str, value: object
) -> None:
    target = valid_config_dict if not section else valid_config_dict[section]
    target[option] = value

    with pytest.raises(ConfigError, match=option):
        Config.from_dict(valid_config_dict, env=TEST_ENV)


def test_mirror_mode_and_dry_run_are_configurable(valid_config_dict: dict) -> None:
    valid_config_dict["sync"] = {"mode": "mirror", "dry_run": True}

    config = Config.from_dict(valid_config_dict, env=TEST_ENV)

    assert config.sync.mode == "mirror"
    assert config.sync.dry_run is True


def test_mirror_mode_defaults_to_dry_run(valid_config_dict: dict) -> None:
    valid_config_dict["sync"] = {"mode": "mirror"}

    config = Config.from_dict(valid_config_dict, env=TEST_ENV)

    assert config.sync.dry_run is True


def test_invalid_sync_mode_raises(valid_config_dict: dict) -> None:
    valid_config_dict["sync"] = {"mode": "replace-everything"}

    with pytest.raises(ConfigError, match="sync.mode"):
        Config.from_dict(valid_config_dict, env=TEST_ENV)


def test_custom_album_separator_is_rejected(valid_config_dict: dict) -> None:
    valid_config_dict["input"]["album_separator"] = "-"

    with pytest.raises(ConfigError, match="fixed to"):
        Config.from_dict(valid_config_dict, env=TEST_ENV)


def test_missing_required_section_raises(valid_config_dict: dict) -> None:
    del valid_config_dict["input"]

    with pytest.raises(ConfigError, match="input"):
        Config.from_dict(valid_config_dict, env=TEST_ENV)


def test_empty_roots_raises(valid_config_dict: dict) -> None:
    valid_config_dict["input"]["roots"] = []

    with pytest.raises(ConfigError, match="roots"):
        Config.from_dict(valid_config_dict, env=TEST_ENV)


def test_state_dir_inside_root_is_rejected(tmp_path: Path) -> None:
    root = tmp_path / "media"
    data = {
        "pixstar": {},
        "input": {"roots": [str(root)]},
        "state_dir": str(root / "state"),
    }

    with pytest.raises(ConfigError, match="must not be inside"):
        Config.from_dict(data, env=TEST_ENV)


def test_root_inside_state_dir_is_rejected(tmp_path: Path) -> None:
    state = tmp_path / "state"
    data = {
        "pixstar": {},
        "input": {"roots": [str(state / "media")]},
        "state_dir": str(state),
    }

    with pytest.raises(ConfigError, match="must not be inside"):
        Config.from_dict(data, env=TEST_ENV)


def test_wrong_type_raises(valid_config_dict: dict) -> None:
    valid_config_dict["pixstar"]["timeout_seconds"] = "soon"

    with pytest.raises(ConfigError, match="timeout_seconds"):
        Config.from_dict(valid_config_dict, env=TEST_ENV)


def test_bool_is_not_accepted_for_int(valid_config_dict: dict) -> None:
    valid_config_dict["input"]["min_file_size_kb"] = True

    with pytest.raises(ConfigError, match="min_file_size_kb"):
        Config.from_dict(valid_config_dict, env=TEST_ENV)


@pytest.mark.parametrize(
    ("section", "option", "value"),
    [
        ("pixstar", "timeout_seconds", 0),
        ("input", "min_file_size_kb", -1),
        ("input", "album_image_limit", 0),
        ("watch", "scan_interval_seconds", -1),
        ("watch", "settle_seconds", -1),
    ],
)
def test_invalid_numeric_ranges_raise(
    valid_config_dict: dict, section: str, option: str, value: int
) -> None:
    valid_config_dict.setdefault(section, {})[option] = value

    with pytest.raises(ConfigError, match=option):
        Config.from_dict(valid_config_dict, env=TEST_ENV)


def test_invalid_logging_level_raises(valid_config_dict: dict) -> None:
    valid_config_dict["logging"] = {"level": "LOUD"}

    with pytest.raises(ConfigError, match="logging.level"):
        Config.from_dict(valid_config_dict, env=TEST_ENV)


def test_relative_logging_file_is_inside_state_dir(valid_config_dict: dict) -> None:
    valid_config_dict["logging"] = {"file": "logs/uploader.log"}

    config = Config.from_dict(valid_config_dict, env=TEST_ENV)

    assert (
        config.logging.file
        == Path(valid_config_dict["state_dir"]) / "logs/uploader.log"
    )


def test_logging_file_outside_state_dir_is_rejected(valid_config_dict: dict) -> None:
    valid_config_dict["logging"] = {"file": "../outside.log"}

    with pytest.raises(ConfigError, match="inside state_dir"):
        Config.from_dict(valid_config_dict, env=TEST_ENV)


@pytest.mark.parametrize(
    ("option", "value"),
    [("max_bytes", 0), ("backup_count", -1)],
)
def test_invalid_logging_rotation_values_raise(
    valid_config_dict: dict, option: str, value: int
) -> None:
    valid_config_dict["logging"] = {option: value}

    with pytest.raises(ConfigError, match=option):
        Config.from_dict(valid_config_dict, env=TEST_ENV)


def test_state_dir_symlink_into_input_root_is_rejected(tmp_path: Path) -> None:
    root = tmp_path / "media"
    root.mkdir()
    alias = tmp_path / "media-alias"
    try:
        alias.symlink_to(root, target_is_directory=True)
    except OSError:
        pytest.skip("directory symlinks are not available")
    data = {
        "pixstar": {},
        "input": {"roots": [str(root)]},
        "state_dir": str(alias / "state"),
    }

    with pytest.raises(ConfigError, match="must not be inside"):
        Config.from_dict(data, env=TEST_ENV)


def test_load_config_reads_yaml(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "media"
    state = tmp_path / "state"
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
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

    monkeypatch.setenv(USERNAME_ENV_VAR, "user")
    monkeypatch.setenv(PASSWORD_ENV_VAR, "secret")
    config = load_config(config_file)

    assert config.pixstar.username == "user"
    assert config.input.roots == (root,)


def test_load_config_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.yaml")


def test_load_config_empty_file_raises(tmp_path: Path) -> None:
    config_file = tmp_path / "empty.yaml"
    config_file.write_text("", encoding="utf-8")

    with pytest.raises(ConfigError, match="empty"):
        load_config(config_file)
