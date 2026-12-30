"""``.pixstarignore`` handling.

The ignore file uses the exact same syntax as ``.gitignore`` (this is delegated
to :mod:`pathspec`'s ``gitwildmatch`` implementation), so both excludes and
``!`` re-includes behave the way users already know from git.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path, PurePath

from pathspec import PathSpec


def _select_pattern_factory() -> str:
    """Pick the gitignore pattern factory name supported by this pathspec.

    pathspec >= 1.0 renamed ``"gitwildmatch"`` to ``"gitignore"`` and deprecated
    the old name. Probing with an empty pattern list avoids emitting the
    deprecation warning (no pattern objects are constructed) while staying
    compatible with the older 0.12-era releases.
    """

    for name in ("gitignore", "gitwildmatch"):
        try:
            PathSpec.from_lines(name, [])
        except Exception:  # noqa: BLE001 - any lookup failure means "try next"
            continue
        return name
    raise RuntimeError("pathspec has no usable gitignore pattern factory")


_PATTERN_FACTORY = _select_pattern_factory()


class IgnoreMatcher:
    """Matches paths (relative to an input root) against gitignore-style rules."""

    def __init__(self, spec: PathSpec) -> None:
        self._spec = spec

    @classmethod
    def from_lines(cls, lines: Iterable[str]) -> IgnoreMatcher:
        return cls(PathSpec.from_lines(_PATTERN_FACTORY, lines))

    @classmethod
    def empty(cls) -> IgnoreMatcher:
        """A matcher that never excludes anything."""

        return cls.from_lines([])

    @classmethod
    def from_file(cls, path: str | PurePath) -> IgnoreMatcher:
        """Load rules from an ignore file. A missing file yields an empty matcher."""

        file_path = Path(path)
        if not file_path.is_file():
            return cls.empty()
        text = file_path.read_text(encoding="utf-8")
        return cls.from_lines(text.splitlines())

    def is_ignored(self, relative_path: str | PurePath) -> bool:
        """Whether ``relative_path`` (a file) is excluded."""

        return self._spec.match_file(_normalise(relative_path))

    def is_ignored_dir(self, relative_path: str | PurePath) -> bool:
        """Whether a *directory* is excluded (so the walk can be pruned).

        A trailing slash is appended so that directory-only rules such as
        ``cache/`` match, mirroring git's behaviour.
        """

        normalised = _normalise(relative_path).rstrip("/")
        if not normalised:
            return False
        return self._spec.match_file(normalised + "/")


def _normalise(relative_path: str | PurePath) -> str:
    """Normalise to a forward-slash relative path string."""

    text = str(relative_path).replace("\\", "/")
    return text.lstrip("/")
