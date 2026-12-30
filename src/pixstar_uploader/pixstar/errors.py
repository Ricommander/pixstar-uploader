"""Exceptions raised by the Pix-Star client."""

from __future__ import annotations


class PixstarError(Exception):
    """Base class for all Pix-Star client errors."""


class PixstarAuthError(PixstarError):
    """Login failed or the session is not authenticated."""
