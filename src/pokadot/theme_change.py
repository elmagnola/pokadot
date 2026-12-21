"""Resolve a theme pick into the concrete name config.toml should hold.

Shared by the `preference` action and POST /api/preferences, so the phone and
config.toml can never mean different things by "next theme".
"""

from __future__ import annotations

from pathlib import Path

from .config import THEME_NAME as THEME_NAME_PATTERN, theme_names, theme_path
from .model import PREFERENCE_KEYS, PREFERENCE_TARGET_VERBS, PREFERENCE_THEME_NAME


class ThemeChangeError(Exception):
    def __init__(self, path: str, message: str) -> None:
        super().__init__(f"{path}: {message}" if path else message)


def _cycle_theme(config_dir: Path, current: str | None, step: int) -> str:
    names = theme_names(config_dir)
    if not names:
        raise ThemeChangeError(PREFERENCE_THEME_NAME, "no themes are installed")
    if current not in names:
        return names[0] if step > 0 else names[-1]
    return names[(names.index(current) + step) % len(names)]


def resolve_theme_change(config_dir: Path, current: str | None, key: str, value: object) -> str | None:
    """Return the [theme] name to write, or None to clear it."""
    if key != PREFERENCE_THEME_NAME:
        raise ThemeChangeError(key, f"must be one of {', '.join(PREFERENCE_KEYS)}")
    if isinstance(value, str) and value in PREFERENCE_TARGET_VERBS:
        if value == "reset":
            return None
        return _cycle_theme(config_dir, current, 1 if value == "next" else -1)
    if not isinstance(value, str):
        raise ThemeChangeError(key, "expected a theme name")
    if not THEME_NAME_PATTERN.match(value):
        raise ThemeChangeError(key, "invalid theme name")
    if not theme_path(config_dir, value).is_file():
        raise ThemeChangeError(key, f"no theme named '{value}'")
    return value
