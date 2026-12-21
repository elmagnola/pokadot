"""KDE/XDG launcher entries for toggle and uninstall.

`Exec=` cannot be a shell pipeline, so each entry runs one executable by its
absolute path from a checkout. That path is baked in when the file is written,
so moving the checkout needs `pokadot desktop` again (or `pokadot init`).
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

ICON_SOURCE = REPO_ROOT / "frontend" / "icons" / "icon-192.png"
ICON_NAME = "pokadot"
SYSTEM_APPLICATIONS_DIR = Path("/usr/share/applications")
SYSTEM_ICON_DIR = Path("/usr/share/icons/hicolor/192x192/apps")

ENTRIES = (
    {
        "file": "pokadot-toggle.desktop",
        "name": "Pokadot Toggle",
        "comment": "Start or stop the pokadot services (toggles based on current state)",
        "exec": REPO_ROOT / "bin" / "pokadot",
        "arguments": ["toggle"],
        "keywords": "pokadot;streamdeck;panel;start;stop;toggle;",
    },
    {
        "file": "pokadot-uninstall.desktop",
        "name": "Pokadot Uninstall",
        "comment": "Remove the pokadot services and, if you confirm, its config",
        "exec": REPO_ROOT / "bin" / "pokadot",
        "arguments": ["uninstall"],
        "keywords": "pokadot;streamdeck;panel;uninstall;remove;",
        "terminal": True,
    },
)


LEGACY_ENTRY_FILES = (
    "pokadot-start.desktop",
    "pokadot-stop.desktop",
    "pokadot-deck.desktop",
)


def _quote(executable: Path, arguments: list[str]) -> str:
    parts = [str(executable), *arguments]
    return " ".join(_quote_one(part) for part in parts)


def _quote_one(part: str) -> str:
    if not any(character in part for character in ' "\'\\$`'):
        return part
    escaped = part.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace("$", "\\$")
    return f'"{escaped}"'


def render_entry(entry: dict) -> str:
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        "Version=1.0",
        f"Name={entry['name']}",
        f"Comment={entry['comment']}",
        f"Exec={_quote(entry['exec'], entry['arguments'])}",
        f"Icon={ICON_NAME}",
        f"Keywords={entry['keywords']}",
        "Categories=Utility;",
        "StartupNotify=false",
    ]
    if entry.get("terminal"):
        lines.append("Terminal=true")
    return "\n".join(lines) + "\n"


def data_home() -> Path:
    configured = os.environ.get("XDG_DATA_HOME", "")
    path = Path(configured)
    return path if configured and path.is_absolute() else Path.home() / ".local" / "share"


def install_icon() -> Path | None:
    if not ICON_SOURCE.is_file() or (SYSTEM_ICON_DIR / f"{ICON_NAME}.png").is_file():
        return None
    directory = data_home() / "icons" / "hicolor" / "192x192" / "apps"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{ICON_NAME}.png"
    shutil.copy2(ICON_SOURCE, target)
    return target


def write_entries(destination: Path | None = None) -> list[Path]:
    """Write every launcher entry, overwriting so a moved checkout re-points.

    A packaged install ships the same entries in /usr/share/applications, which
    pacman owns and removes; writing user copies on top would outlive it.
    """
    directory = destination or data_home() / "applications"
    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for entry in ENTRIES:
        if (SYSTEM_APPLICATIONS_DIR / entry["file"]).is_file():
            continue
        path = directory / entry["file"]
        path.write_text(render_entry(entry))
        path.chmod(0o755)
        written.append(path)
    return written


def remove_entries(destination: Path | None = None) -> list[Path]:
    directory = destination or data_home() / "applications"
    removed: list[Path] = []
    for entry in ENTRIES:
        path = directory / entry["file"]
        if path.exists():
            path.unlink()
            removed.append(path)
    for legacy in LEGACY_ENTRY_FILES:
        path = directory / legacy
        if path.exists():
            path.unlink()
            removed.append(path)
    return removed