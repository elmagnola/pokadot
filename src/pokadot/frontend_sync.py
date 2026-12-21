"""Detect frontend files in a config dir that differ from the shipped defaults."""

from __future__ import annotations

from pathlib import Path

FRONTEND_FILES = ("app.js", "index.html", "theme.css")


def stale_frontend_files(config_dir: Path, shipped_dir: Path) -> list[str]:
    target = config_dir / "frontend"
    if not target.is_dir():
        return []
    stale: list[str] = []
    for name in FRONTEND_FILES:
        shipped = shipped_dir / name
        current = target / name
        if not shipped.is_file():
            continue
        if not current.is_file() or current.read_text() != shipped.read_text():
            stale.append(name)
    return stale
