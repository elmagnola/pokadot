"""The built-in Settings pages, generated server-side.

They are not part of config.toml: the server appends them to the layout so a
phone can change the theme or open config files on the PC, and so a fresh
install has somewhere to go. They hold only `preference`, `nav`, fixed detached
`xdg-open` actions and -- where the justfile defines the recipe -- one `just`
action. No command, URL or secret is serialized, and a user page may never
reuse their ids or an id they already use as a nav target.

Layout: the Settings page groups its navigation, two columns in portrait and
six in landscape. Its Edit Files and Themes keys open generated submenus that
return with Back.
"""

from __future__ import annotations

import math
import shlex
from pathlib import Path

from .config import theme_names
from .model import (
    FILES_PAGE_ID,
    SETTINGS_PAGE_ID,
    THEMES_PAGE_ID,
    Appearance,
    Button,
    JustAction,
    JustCheck,
    NavAction,
    PREFERENCE_FLAVOR_NAME,
    PREFERENCE_HAPTICS_NAME,
    PREFERENCE_KEYPRESS_SOUND_NAME,
    PREFERENCE_THEME_NAME,
    PREFERENCE_TOGGLE_VERB,
    Page,
    PreferenceAction,
    ShellAction,
)


BACK_BUTTON_ID = "settings-back"
EDIT_FILES_BUTTON_ID = "settings-edit-files"
EDIT_CONFIG_BUTTON_ID = "settings-edit-config"
EDIT_JUSTFILE_BUTTON_ID = "settings-edit-justfile"
FILES_BACK_BUTTON_ID = "files-back"
THEMES_BUTTON_ID = "settings-themes"
THEMES_BACK_BUTTON_ID = "themes-back"
ADB_BUTTON_ID = "settings-adb-mode"
ADB_RECIPE = "phone-adb-mode-toggle"
ADB_STATE_RECIPE = "phone-adb-wireless"
KEYPRESS_SOUND_BUTTON_ID = "settings-keypress-sound"
HAPTICS_BUTTON_ID = "settings-keypress-vibration"
FLAVOR_PET_BUTTON_ID = "settings-flavor-pet"
THEME_PICK_PREFIX = "settings-pick-"

PORTRAIT_COLUMNS = 2
LANDSCAPE_COLUMNS = 6
ADB_TIMEOUT = 40.0
ADB_STATE_INTERVAL = 10.0


def _pick_button(name: str) -> Button:
    return Button(
        id=f"{THEME_PICK_PREFIX}{name}",
        label=name,
        action=PreferenceAction(set=PREFERENCE_THEME_NAME, to=name),
    )


def _grid_shape(count: int, columns: int) -> tuple[int, int]:
    return columns, max(1, math.ceil(count / columns))


def _responsive_page(page_id: str, buttons: list[Button]) -> Page:
    columns, rows = _grid_shape(len(buttons), PORTRAIT_COLUMNS)
    landscape_columns, landscape_rows = _grid_shape(len(buttons), LANDSCAPE_COLUMNS)
    return Page(
        id=page_id,
        columns=columns,
        rows=rows,
        landscape=(landscape_columns, landscape_rows),
        buttons=tuple(buttons),
        generated=True,
    )


def _adb_button() -> Button:
    """The phone's ADB transport switch: USB in, Wi-Fi out, and back.

    The recipe prints the negotiation step by step and `notice` puts that text
    in the client's message dialog: unlike a theme change, this one has an
    outcome the user has to read (and maybe a cable to unplug). The per-state
    appearance names the active transport in the label and repeats it in the
    sublabel line, so the key reads as a read-out, not just a toggle.
    """
    return Button(
        id=ADB_BUTTON_ID,
        label="Switch Wireless/USB Mode",
        action=JustAction(recipe=ADB_RECIPE, timeout=ADB_TIMEOUT),
        state=JustCheck(recipe=ADB_STATE_RECIPE, interval=ADB_STATE_INTERVAL),
        appearance={
            "off": Appearance(
                label="Switch to Wireless Mode",
                sublabel="CURRENT MODE: USB",
            ),
            "on": Appearance(
                label="Switch to USB Mode",
                sublabel="CURRENT MODE: WIRELESS",
            ),
        },
        notice=True,
    )


def _toggle_button(button_id: str, label: str, preference_key: str) -> Button:
    """One config.toml boolean on a key: the press flips it (`toggle`), and the
    client reads the live state back from /api/preferences to light the cap and
    print it in the sublabel."""
    return Button(
        id=button_id,
        label=label,
        action=PreferenceAction(set=preference_key, to=PREFERENCE_TOGGLE_VERB),
    )


def _edit_file_button(button_id: str, label: str, path: Path) -> Button:
    quoted_path = shlex.quote(str(path))
    return Button(
        id=button_id,
        label=label,
        action=ShellAction(run=f"xdg-open {quoted_path}", mode="detach"),
    )


def settings_page(recipes: set[str] | None = None) -> Page:
    buttons = [
        Button(id=BACK_BUTTON_ID, label="Back", action=NavAction(to="back")),
        Button(
            id=EDIT_FILES_BUTTON_ID,
            label="Edit Files ›",
            action=NavAction(to=FILES_PAGE_ID),
        ),
    ]
    # An install whose justfile predates the recipe does not get a key that can
    # only fail. `None` (no justfile was read) keeps the key, because the
    # recipe ships with the example justfile.
    if recipes is None or ADB_RECIPE in recipes:
        buttons.append(_adb_button())
    buttons.append(_toggle_button(KEYPRESS_SOUND_BUTTON_ID, "Keypress Sound", PREFERENCE_KEYPRESS_SOUND_NAME))
    buttons.append(_toggle_button(HAPTICS_BUTTON_ID, "Keypress Vibration", PREFERENCE_HAPTICS_NAME))
    buttons.append(_toggle_button(FLAVOR_PET_BUTTON_ID, "Flavor Pet", PREFERENCE_FLAVOR_NAME))
    buttons.append(
        Button(id=THEMES_BUTTON_ID, label="Themes ›", action=NavAction(to=THEMES_PAGE_ID))
    )
    return _responsive_page(SETTINGS_PAGE_ID, buttons)


def files_page(config_dir: Path) -> Page:
    buttons = [
        Button(id=FILES_BACK_BUTTON_ID, label="Back", action=NavAction(to="back")),
        _edit_file_button(EDIT_CONFIG_BUTTON_ID, "config.toml", config_dir / "config.toml"),
        _edit_file_button(EDIT_JUSTFILE_BUTTON_ID, "justfile", config_dir / "justfile"),
    ]
    return _responsive_page(FILES_PAGE_ID, buttons)


def themes_page(config_dir: Path) -> Page:
    """The theme picker: one key per installed theme, plus Back to Settings."""
    buttons = [Button(id=THEMES_BACK_BUTTON_ID, label="Back", action=NavAction(to="back"))]
    buttons += [_pick_button(name) for name in theme_names(config_dir)]
    return _responsive_page(THEMES_PAGE_ID, buttons)