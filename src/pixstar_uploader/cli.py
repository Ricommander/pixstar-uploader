"""Command-line interface.

Subcommands:

* ``run``            -- start the daemon (watch + periodic safety scan).
* ``scan``           -- perform a single scan-and-upload, then exit.
* ``delete-albums``  -- delete *all* Pix-Star albums and clear local markers.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence

from . import __version__
from .config import Config, ConfigError, load_config
from .logging_setup import configure_logging
from .pixstar import PixstarClient, PixstarError
from .service import Service

logger = logging.getLogger("pixstar_uploader")

DEFAULT_CONFIG_PATH = "config.yaml"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pixstar-uploader",
        description="Upload images from a watched folder to a Pix-Star frame.",
    )
    parser.add_argument("--version", action="version", version=__version__)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--config",
        default=DEFAULT_CONFIG_PATH,
        metavar="PATH",
        help=f"path to the YAML configuration (default: {DEFAULT_CONFIG_PATH})",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser(
        "run", parents=[common], help="run the daemon continuously"
    )
    run_parser.add_argument(
        "--reset",
        action="store_true",
        help="delete all albums and local markers before the first scan",
    )
    run_parser.add_argument(
        "--yes",
        action="store_true",
        help="confirm the destructive reset (required with --reset)",
    )

    subparsers.add_parser(
        "scan", parents=[common], help="run a single scan-and-upload, then exit"
    )

    delete_parser = subparsers.add_parser(
        "delete-albums",
        parents=[common],
        help="delete ALL Pix-Star albums and clear local markers",
    )
    delete_parser.add_argument(
        "--yes",
        action="store_true",
        help="confirm the destructive deletion (required, non-interactive)",
    )

    return parser


def dispatch(args: argparse.Namespace, service: Service) -> int:
    """Route a parsed command to the service. Returns a process exit code."""

    if args.command == "run":
        if args.reset and not args.yes:
            print(
                "Refusing to reset without --yes.",
                file=sys.stderr,
            )
            return 2
        service.run(reset=args.reset)
        return 0

    if args.command == "scan":
        service.login()
        service.run_once()
        return 0

    if args.command == "delete-albums":
        if not args.yes:
            print(
                "Refusing to delete all albums without --yes.",
                file=sys.stderr,
            )
            return 2
        service.login()
        service.delete_all_albums()
        return 0

    raise AssertionError(f"unhandled command: {args.command}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2

    configure_logging(config.logging)
    logger.info("starting pixstar-uploader version %s", __version__)

    service = _build_service(config)

    try:
        return dispatch(args, service)
    except PixstarError as exc:
        logger.error("Pix-Star error: %s", exc)
        return 1
    except KeyboardInterrupt:
        logger.info("interrupted")
        return 130


def _build_service(config: Config) -> Service:
    client = PixstarClient(
        config.pixstar.base_url, timeout=config.pixstar.timeout_seconds
    )
    return Service(config, client)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
