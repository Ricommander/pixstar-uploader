"""Value objects returned by the Pix-Star client."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Album:
    id: str
    name: str


@dataclass(frozen=True)
class Photo:
    id: str
    name: str
