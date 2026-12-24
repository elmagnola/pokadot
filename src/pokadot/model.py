"""Typed config model and layout serialization (secrets never leave here)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

STATE_NAMES = ("on", "off", "unknown")

PREFERENCE_THEME_NAME = "theme.name"
PREFERENCE_KEYPRESS_SOUND_NAME = "keypress-sound.enabled"
PREFERENCE_HAPTICS_NAME = "haptics.enabled"
PREFERENCE_FLAVOR_NAME = "flavor.enabled"
# A toggle key asks for the opposite of whatever config.toml holds right now.
PREFERENCE_TOGGLE_VERB = "toggle"
PREFERENCE_KEYS = (
    PREFERENCE_THEME_NAME,
    PREFERENCE_KEYPRESS_SOUND_NAME,
    PREFERENCE_HAPTICS_NAME,
    PREFERENCE_FLAVOR_NAME,
)

SETTINGS_PAGE_ID = "settings"
FILES_PAGE_ID = "settings-files"
THEMES_PAGE_ID = "settings-themes"
GENERATED_PAGE_IDS = (SETTINGS_PAGE_ID, FILES_PAGE_ID, THEMES_PAGE_ID)
PREFERENCE_TARGET_VERBS = ("next", "prev", "reset")
APPEARANCE_KEYS = ("label", "icon", "color", "sublabel")

FLAVOR_ALIGNMENTS = ("left", "right")
DEFAULT_FLAVOR_HEIGHT_PERCENT = 15.0
DEFAULT_FLAVOR_ALIGN = "right"
DEFAULT_FLAVOR_LANDSCAPE_HEIGHT_PERCENT = 85.0
DEFAULT_FLAVOR_FOLDER = "flavor"
DEFAULT_KEYPRESS_SOUND_FOLDER = "sounds/keypress"
DEFAULT_KEYPRESS_SOUND_VOLUME = 0.6
DEFAULT_HAPTICS_DURATION_MS = 100
MAX_HAPTICS_DURATION_MS = 1000


@dataclass(frozen=True)
class FlavorPlacement:
    height_percent: float = DEFAULT_FLAVOR_HEIGHT_PERCENT
    align: str = DEFAULT_FLAVOR_ALIGN

    def as_payload(self) -> dict[str, Any]:
        return {"height_percent": self.height_percent, "align": self.align}


@dataclass(frozen=True)
class KeypressSound:
    """One clip per press, chosen at random from `folder` (relative to the config dir)."""

    enabled: bool = False
    folder: str = ""
    files: tuple[str, ...] = ()
    volume: float = DEFAULT_KEYPRESS_SOUND_VOLUME

    def as_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"enabled": self.enabled}
        if self.enabled and self.files:
            payload["urls"] = [f"/api/sound/{name}" for name in self.files]
            payload["volume"] = self.volume
        return payload


@dataclass(frozen=True)
class Haptics:
    """Keypress buzz. `serial` picks the adb device and never reaches the client."""

    enabled: bool = False
    duration_ms: int = DEFAULT_HAPTICS_DURATION_MS
    serial: str = ""
    bypass_settings: bool = True

    def as_payload(self) -> dict[str, Any]:
        return {"enabled": self.enabled}


@dataclass(frozen=True)
class FlavorSettings:
    portrait: FlavorPlacement = FlavorPlacement()
    landscape: FlavorPlacement = FlavorPlacement(
        height_percent=DEFAULT_FLAVOR_LANDSCAPE_HEIGHT_PERCENT
    )
    opacity: float = 0.0

    def as_payload(self) -> dict[str, Any]:
        return {
            "portrait": self.portrait.as_payload(),
            "landscape": self.landscape.as_payload(),
            "opacity": self.opacity,
        }


THEME_COLOR_FIELDS = (
    "chassis",
    "chassis_shade",
    "accent_live",
    "accent_focus",
    "accent_readout",
    "underglow",
    "underglow_core",
    "keycap",
    "keycap_pressed",
    "on",
    "error",
)


@dataclass(frozen=True)
class Theme:
    name: str = ""
    chassis: str | None = None
    chassis_shade: str | None = None
    accent_live: str | None = None
    accent_focus: str | None = None
    accent_readout: str | None = None
    underglow: str | None = None
    underglow_core: str | None = None
    keycap: str | None = None
    keycap_pressed: str | None = None
    on: str | None = None
    error: str | None = None

    def as_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"name": self.name}
        for name in THEME_COLOR_FIELDS:
            if (value := getattr(self, name)) is not None:
                payload[name] = value
        return payload


@dataclass(frozen=True)
class ShellAction:
    run: str
    mode: str = "wait"
    timeout: float = 10.0
    on_repeat: str = "ignore"
    min_interval: float = 0.0
    type: str = field(default="shell", init=False)


@dataclass(frozen=True)
class JustAction:
    """Runs a named recipe from <config_dir>/justfile via `just`.

    The recipe text lives on disk, so an edit takes effect on the next press
    with no reload. The default action type.
    """

    recipe: str
    mode: str = "wait"
    timeout: float = 10.0
    on_repeat: str = "ignore"
    min_interval: float = 0.0
    args: tuple[str, ...] = ()
    type: str = field(default="just", init=False)


@dataclass(frozen=True)
class HttpAction:
    url: str
    method: str = "GET"
    headers: dict[str, str] = field(default_factory=dict)
    json: Any = None
    body: str | None = None
    timeout: float = 10.0
    type: str = field(default="http", init=False)


@dataclass(frozen=True)
class ObsAction:
    request: str
    data: dict[str, Any] = field(default_factory=dict)
    type: str = field(default="obs", init=False)


@dataclass(frozen=True)
class NavAction:
    to: str
    type: str = field(default="nav", init=False)


@dataclass(frozen=True)
class PreferenceAction:
    set: str
    to: str
    type: str = field(default="preference", init=False)


Action = (
    ShellAction
    | JustAction
    | HttpAction
    | ObsAction
    | NavAction
    | PreferenceAction
)


@dataclass(frozen=True)
class TrackedCheck:
    check: str = "tracked"


@dataclass(frozen=True)
class ProcessCheck:
    name: str | None = None
    pattern: str | None = None
    interval: float = 1.0
    check: str = "process"


@dataclass(frozen=True)
class CommandCheck:
    run: str
    interval: float = 1.0
    timeout: float = 2.0
    check: str = "command"


@dataclass(frozen=True)
class JustCheck:
    recipe: str
    interval: float = 1.0
    timeout: float = 2.0
    check: str = field(default="just", init=False)


@dataclass(frozen=True)
class ObsCheck:
    source: str
    check: str = "obs"


StateCheck = TrackedCheck | ProcessCheck | CommandCheck | JustCheck | ObsCheck


@dataclass(frozen=True)
class Appearance:
    label: str | None = None
    icon: str | None = None
    color: str | None = None
    sublabel: str | None = None


@dataclass(frozen=True)
class Button:
    id: str
    label: str
    action: Action
    icon: str | None = None
    color: str | None = None
    pos: tuple[int, int] | None = None
    span: tuple[int, int] | None = None
    auto_pos: bool = False
    confirm: str | None = None
    state: StateCheck | None = None
    appearance: dict[str, Appearance] = field(default_factory=dict)
    notice: bool = False


@dataclass(frozen=True)
class Page:
    id: str
    columns: int
    rows: int
    buttons: tuple[Button, ...]
    landscape: tuple[int, int] | None = None
    generated: bool = False


@dataclass(frozen=True)
class ObsIntegration:
    host: str
    port: int
    password: str | None


@dataclass(frozen=True)
class Config:
    port: int
    tunnel_autolaunch: bool
    pages: tuple[Page, ...]
    obs: ObsIntegration | None
    content_version: str
    tray_enabled: bool = True
    theme: Theme = Theme()
    flavor_enabled: bool = True
    flavor_cycle_seconds: float = 0.0
    flavor_folder: str = DEFAULT_FLAVOR_FOLDER
    flavor: FlavorSettings = FlavorSettings()
    keypress_sound: KeypressSound = KeypressSound()
    haptics: Haptics = Haptics()

    @property
    def buttons(self) -> dict[str, Button]:
        return {button.id: button for page in self.pages for button in page.buttons}

    def find_button(self, button_id: str) -> Button | None:
        return self.buttons.get(button_id)


def _appearance_payload(appearance: Appearance) -> dict[str, Any]:
    return {
        key: value
        for key, value in (
            ("label", appearance.label),
            ("icon", appearance.icon),
            ("color", appearance.color),
            ("sublabel", appearance.sublabel),
        )
        if value is not None
    }


def _button_payload(button: Button) -> dict[str, Any]:
    payload: dict[str, Any] = {"id": button.id, "label": button.label}
    for key, value in (("icon", button.icon), ("color", button.color), ("confirm", button.confirm)):
        if value is not None:
            payload[key] = value
    if button.pos is not None and not button.auto_pos:
        payload["pos"] = list(button.pos)
    if button.span is not None:
        payload["span"] = list(button.span)
    if isinstance(button.state, ObsCheck):
        payload["event_driven"] = True
    nav_target = None
    if isinstance(button.action, NavAction):
        nav_target = button.action.to
    payload["nav"] = nav_target
    if isinstance(button.action, PreferenceAction):
        payload["control"] = "preference"
        payload["preference"] = {"set": button.action.set, "to": button.action.to}
    if button.notice:
        payload["notice"] = True
    payload["appearance"] = {
        name: _appearance_payload(appearance)
        for name, appearance in button.appearance.items()
    }
    return payload


def _page_payload(page: Page) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": page.id,
        "columns": page.columns,
        "rows": page.rows,
        "buttons": [_button_payload(button) for button in page.buttons],
    }
    if page.landscape is not None:
        payload["landscape"] = {"columns": page.landscape[0], "rows": page.landscape[1]}
    if page.generated:
        payload["generated"] = True
    return payload


def layout_payload(config: Config) -> dict[str, Any]:
    return {
        "version": config.content_version,
        "pages": [_page_payload(page) for page in config.pages],
        "obs": config.obs is not None,
        "theme": config.theme.as_payload(),
        "flavor": config.flavor.as_payload(),
        "keypress_sound": config.keypress_sound.as_payload(),
        "haptics": config.haptics.as_payload(),
    }


def layout_content_version(layout_content: Any) -> str:
    encoded = json.dumps(layout_content, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:12]


def layout_version(config: Config) -> str:
    """The hash of what the client renders: pages, theme and flavor, never secrets."""
    payload = layout_payload(config)
    return layout_content_version(
        {
            "pages": payload["pages"],
            "theme": payload["theme"],
            "flavor": payload["flavor"],
            "keypress_sound": payload["keypress_sound"],
            "haptics": payload["haptics"],
        }
    )
