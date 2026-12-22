"""Load and validate config.toml / secrets.toml into the typed model."""

from __future__ import annotations

import contextlib
import os
import re
import subprocess
import tempfile
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .keypress_sound import SOUND_CONTENT_TYPES, sound_files
from .model import (
    APPEARANCE_KEYS,
    DEFAULT_FLAVOR_ALIGN,
    DEFAULT_FLAVOR_FOLDER,
    DEFAULT_FLAVOR_HEIGHT_PERCENT,
    DEFAULT_FLAVOR_LANDSCAPE_HEIGHT_PERCENT,
    DEFAULT_HAPTICS_DURATION_MS,
    DEFAULT_KEYPRESS_SOUND_FOLDER,
    DEFAULT_KEYPRESS_SOUND_VOLUME,
    MAX_HAPTICS_DURATION_MS,
    FLAVOR_ALIGNMENTS,
    GENERATED_PAGE_IDS,
    PREFERENCE_KEYS,
    STATE_NAMES,
    THEME_COLOR_FIELDS,
    Appearance,
    Button,
    CommandCheck,
    Config,
    FlavorPlacement,
    FlavorSettings,
    Haptics,
    HttpAction,
    JustAction,
    JustCheck,
    KeypressSound,
    NavAction,
    ObsAction,
    ObsCheck,
    ObsIntegration,
    Page,
    PreferenceAction,
    ProcessCheck,
    ShellAction,
    Theme,
    TrackedCheck,
    layout_version,
)

DEFAULT_PORT = 8765
SOUNDS_DIR_NAME = "sounds"
THEMES_DIR_NAME = "themes"
THEME_FILE_SUFFIX = ".toml"
THEME_NAME = re.compile(r"^[A-Za-z0-9_-]+$")
SECRET_REF = re.compile(r"\$\{secrets\.([A-Za-z0-9_.-]+)\}")
COLOR_VALUE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
TABLE_HEADER = re.compile(r"^\s*\[([^\[\]]+)]\s*(?:#.*)?$")
INLINE_THEME = re.compile(r"^\s*theme\s*=\s*\{.*\}\s*(?:#.*)?$")
THEME_NAME_KEY = re.compile(r"^\s*(?:name|\"name\"|'name')\s*=")
ENABLED_KEY = re.compile(r"^\s*(?:enabled|\"enabled\"|'enabled')\s*=")


class ConfigError(Exception):
    def __init__(self, path: str, message: str) -> None:
        super().__init__(f"{path}: {message}" if path else message)


class SecretsError(ConfigError):
    pass


class UnknownKeyError(ConfigError):
    pass


@dataclass
class LoadResult:
    config: Config | None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.config is not None


SERVER_KEYS = {"port"}
TUNNEL_KEYS = {"autolaunch"}
TRAY_KEYS = {"enabled"}
FLAVOR_CONFIG_KEYS = {"enabled", "cycle_seconds", "folder", "portrait", "landscape", "opacity"}
FLAVOR_MAX_CYCLE_SECONDS = 86400
FLAVOR_PLACEMENT_KEYS = {"height_percent", "align"}
THEME_KEYS = set(THEME_COLOR_FIELDS) | {"name"}
KEYPRESS_SOUND_KEYS = {"enabled", "folder", "volume"}
HAPTICS_KEYS = {"enabled", "duration_ms", "serial", "bypass_settings"}
CONFIG_KEYS = {
    "server",
    "tunnel",
    "tray",
    "integrations",
    "theme",
    "flavor",
    "keypress-sound",
    "haptics",
    "page",
}
FLAVOR_MAX_PERCENT = 100
INTEGRATION_NAMES = {"obs"}
OBS_KEYS = {"host", "port", "password"}
PAGE_KEYS = {"id", "columns", "rows", "landscape", "button"}
LANDSCAPE_KEYS = {"columns", "rows"}
BUTTON_KEYS = {"id", "label", "icon", "color", "pos", "span", "confirm", "action", "state", "appearance", "notice"}
ACTION_KEYS = {
    "just": {"type", "recipe", "args", "mode", "timeout", "on_repeat", "min_interval"},
    "shell": {"type", "run", "mode", "timeout", "on_repeat", "min_interval"},
    "http": {"type", "url", "method", "headers", "json", "body", "timeout"},
    "obs": {"type", "request", "data"},
    "nav": {"type", "to"},
    "preference": {"type", "set", "to"},
}
CHECK_KEYS = {
    "tracked": {"check"},
    "process": {"check", "name", "pattern", "interval"},
    "command": {"check", "run", "interval", "timeout"},
    "just": {"check", "recipe", "interval", "timeout"},
    "obs": {"check", "source"},
}
DEFAULT_ACTION_TYPE = "just"
JUSTFILE_NAME = "justfile"
JUST_BINARY = "just"
JUST_SUMMARY_TIMEOUT = 10
SHELL_MODES = ("wait", "detach")
ON_REPEAT_MODES = ("ignore", "restart", "parallel")
CONFIRM_MODES = ("hold", "double")
NAV_KEYWORDS = ("back", "home")
OBS_SOURCES = ("recording", "streaming")
OBS_SOURCE_PREFIXES = ("scene:", "mute:")
HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")


def sounds_dir(config_dir: Path) -> Path:
    return config_dir / SOUNDS_DIR_NAME


def themes_dir(config_dir: Path) -> Path:
    return config_dir / THEMES_DIR_NAME


def theme_path(config_dir: Path, name: str) -> Path:
    return themes_dir(config_dir) / f"{name}{THEME_FILE_SUFFIX}"


def theme_names(config_dir: Path) -> list[str]:
    folder = themes_dir(config_dir)
    try:
        if not folder.is_dir():
            return []
        return sorted(
            path.stem
            for path in folder.iterdir()
            if path.is_file()
            and path.suffix == THEME_FILE_SUFFIX
            and THEME_NAME.match(path.stem)
        )
    except OSError:
        return []


def default_config_dir() -> Path:
    # POKADOT_CONFIG_DIR is the documented name; the lower-case spelling is a
    # legacy alias kept so existing shells keep working (AGENTS.md §6).
    override = os.environ.get("POKADOT_CONFIG_DIR") or os.environ.get("pokadot_CONFIG_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "pokadot"


def _expect_mapping(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConfigError(path, f"expected a table, got {type(value).__name__}")
    return value


def _expect_str(value: Any, path: str) -> str:
    if not isinstance(value, str) or value == "":
        raise ConfigError(path, "expected a non-empty string")
    return value


def _expect_string_tuple(value: Any, path: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ConfigError(path, "expected a list of strings")
    items: list[str] = []
    for index, item in enumerate(value):
        item_path = f"{path}[{index}]"
        item = _expect_str(item, item_path)
        if "\0" in item:
            raise ConfigError(item_path, "must not contain a NUL byte")
        items.append(item)
    return tuple(items)


def _expect_folder(value: Any, path: str) -> str:
    """A folder path relative to the config dir, normalised for display."""
    folder = _expect_str(value, path)
    candidate = Path(folder)
    if candidate.is_absolute() or ".." in candidate.parts or folder.startswith("~"):
        raise ConfigError(path, "expected a folder path inside the config directory")
    return candidate.as_posix()


def _expect_color(value: Any, path: str) -> str:
    if not isinstance(value, str) or not COLOR_VALUE.match(value):
        raise ConfigError(path, "expected a hex colour like '#1a2b3c'")
    return value


def _expect_button_color(value: Any, path: str) -> str:
    """A cap colour: a hex literal, or a theme colour name the palette fills in."""
    if isinstance(value, str) and value in THEME_COLOR_FIELDS:
        return value
    if not isinstance(value, str) or not COLOR_VALUE.match(value):
        roles = ", ".join(THEME_COLOR_FIELDS)
        raise ConfigError(path, f"expected a hex colour like '#1a2b3c' or a theme colour ({roles})")
    return value


def _expect_number(value: Any, path: str, *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(path, "expected a number")
    if positive and value <= 0:
        raise ConfigError(path, "expected a positive number")
    if not positive and value < 0:
        raise ConfigError(path, "expected a non-negative number")
    return float(value)


def _expect_int(value: Any, path: str, *, positive: bool = False) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(path, "expected an integer")
    if positive and value <= 0:
        raise ConfigError(path, "expected a positive integer")
    return value


def _expect_bool(value: Any, path: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(path, "expected true or false")
    return value


def _resolve_secrets(value: Any, secrets: dict[str, Any], path: str) -> Any:
    if isinstance(value, str):
        def replace(match: re.Match[str]) -> str:
            name = match.group(1)
            if name not in secrets:
                raise SecretsError(path, f"missing secret '{name}'")
            resolved = secrets[name]
            if isinstance(resolved, (dict, list)):
                raise SecretsError(path, f"secret '{name}' is not a scalar value")
            return str(resolved)

        return SECRET_REF.sub(replace, value)
    if isinstance(value, dict):
        return {key: _resolve_secrets(item, secrets, path) for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve_secrets(item, secrets, path) for item in value]
    return value


def _reject_unknown_keys(table: dict[str, Any], allowed: set[str], path: str) -> None:
    unknown = sorted(set(table) - allowed)
    if not unknown:
        return
    if len(unknown) == 1:
        raise UnknownKeyError(path, f"unknown key '{unknown[0]}'")
    listed = ", ".join(f"'{key}'" for key in unknown)
    raise UnknownKeyError(path, f"unknown keys {listed}")


def _position_pair(value: Any, path: str) -> tuple[int, int]:
    if not isinstance(value, list) or len(value) != 2:
        raise ConfigError(path, "expected a list of two integers")
    return (_expect_int(value[0], path, positive=True), _expect_int(value[1], path, positive=True))


def _parse_action(raw: Any, path: str) -> ShellAction | JustAction | HttpAction | ObsAction | NavAction | PreferenceAction:
    action = _expect_mapping(raw, path)
    # just is the default runner: `action = { recipe = "x" }` runs recipe x.
    action_type = action.get("type", DEFAULT_ACTION_TYPE)
    if action_type not in ACTION_KEYS:
        raise ConfigError(path, f"key 'type' must be one of {', '.join(sorted(ACTION_KEYS))}")
    _reject_unknown_keys(action, ACTION_KEYS[action_type], path)

    if action_type in ("shell", "just"):
        if action_type == "shell":
            command = _expect_str(action.get("run"), f"{path}.run")
        else:
            command = _expect_str(action.get("recipe"), f"{path}.recipe")
        mode = action.get("mode", "wait")
        if mode not in SHELL_MODES:
            raise ConfigError(f"{path}.mode", f"must be one of {', '.join(SHELL_MODES)}")
        on_repeat = action.get("on_repeat", "ignore")
        if on_repeat not in ON_REPEAT_MODES:
            raise ConfigError(f"{path}.on_repeat", f"must be one of {', '.join(ON_REPEAT_MODES)}")
        timeout = _expect_number(action.get("timeout", 10), f"{path}.timeout", positive=True)
        fields = {
            "mode": mode,
            "timeout": timeout,
            "on_repeat": on_repeat,
            "min_interval": _expect_number(action.get("min_interval", 0), f"{path}.min_interval"),
        }
        if action_type == "shell":
            return ShellAction(run=command, **fields)
        fields["args"] = _expect_string_tuple(action.get("args", []), f"{path}.args")
        return JustAction(recipe=command, **fields)

    if action_type == "http":
        url = _expect_str(action.get("url"), f"{path}.url")
        method = _expect_str(action.get("method", "GET"), f"{path}.method").upper()
        if method not in HTTP_METHODS:
            raise ConfigError(f"{path}.method", f"unsupported HTTP method '{method}'")
        headers_raw = _expect_mapping(action.get("headers", {}), f"{path}.headers")
        headers = {
            str(key): _expect_str(value, f"{path}.headers.{key}")
            for key, value in headers_raw.items()
        }
        has_json = "json" in action
        has_body = "body" in action
        if has_json and has_body:
            raise ConfigError(path, "use either 'json' or 'body', not both")
        body = action.get("body")
        if has_body:
            body = _expect_str(body, f"{path}.body")
        return HttpAction(
            url=url,
            method=method,
            headers=headers,
            json=action.get("json") if has_json else None,
            body=body,
            timeout=_expect_number(action.get("timeout", 10), f"{path}.timeout", positive=True),
        )

    if action_type == "obs":
        request = _expect_str(action.get("request"), f"{path}.request")
        data = _expect_mapping(action.get("data", {}), f"{path}.data")
        return ObsAction(request=request, data=dict(data))

    if action_type == "preference":
        key = _expect_str(action.get("set"), f"{path}.set")
        if key not in PREFERENCE_KEYS:
            raise ConfigError(f"{path}.set", f"must be one of {', '.join(PREFERENCE_KEYS)}")
        return PreferenceAction(set=key, to=_expect_str(action.get("to"), f"{path}.to"))

    to = _expect_str(action.get("to"), f"{path}.to")
    return NavAction(to=to)


def _parse_state(raw: Any, path: str, action_validated: Any) -> Any:
    state = _expect_mapping(raw, path)
    check = state.get("check")
    if check not in CHECK_KEYS:
        raise ConfigError(f"{path}.check", f"must be one of {', '.join(sorted(CHECK_KEYS))}")
    _reject_unknown_keys(state, CHECK_KEYS[check], path)

    if check == "tracked":
        detach_action = isinstance(action_validated, (ShellAction, JustAction)) and action_validated.mode == "detach"
        if not detach_action:
            raise ConfigError(path, "'tracked' requires a shell or just action with mode = 'detach'")
        return TrackedCheck()

    if check == "process":
        has_name = "name" in state
        has_pattern = "pattern" in state
        if has_name == has_pattern:
            raise ConfigError(path, "requires exactly one of 'name' or 'pattern'")
        name = _expect_str(state["name"], f"{path}.name") if has_name else None
        pattern = _expect_str(state["pattern"], f"{path}.pattern") if has_pattern else None
        return ProcessCheck(
            name=name,
            pattern=pattern,
            interval=_expect_number(state.get("interval", 1), f"{path}.interval", positive=True),
        )

    if check == "command":
        return CommandCheck(
            run=_expect_str(state.get("run"), f"{path}.run"),
            interval=_expect_number(state.get("interval", 1), f"{path}.interval", positive=True),
            timeout=_expect_number(state.get("timeout", 2), f"{path}.timeout", positive=True),
        )

    if check == "just":
        return JustCheck(
            recipe=_expect_str(state.get("recipe"), f"{path}.recipe"),
            interval=_expect_number(state.get("interval", 1), f"{path}.interval", positive=True),
            timeout=_expect_number(state.get("timeout", 2), f"{path}.timeout", positive=True),
        )

    source = _expect_str(state.get("source"), f"{path}.source")
    if source in OBS_SOURCES:
        return ObsCheck(source=source)
    for prefix in OBS_SOURCE_PREFIXES:
        if source.startswith(prefix) and source[len(prefix):]:
            return ObsCheck(source=source)
    raise ConfigError(
        f"{path}.source",
        "must be 'recording', 'streaming', 'scene:<name>' or 'mute:<input>'",
    )


def _parse_appearance(raw: Any, path: str) -> dict[str, Appearance]:
    table = _expect_mapping(raw, path)
    result: dict[str, Appearance] = {}
    for state_name, values in table.items():
        if state_name not in STATE_NAMES:
            raise ConfigError(path, f"unknown state '{state_name}'")
        value_path = f"{path}.{state_name}"
        values_map = _expect_mapping(values, value_path)
        _reject_unknown_keys(values_map, set(APPEARANCE_KEYS), value_path)
        result[state_name] = Appearance(
            label=_expect_str(values_map["label"], f"{value_path}.label") if "label" in values_map else None,
            icon=_expect_str(values_map["icon"], f"{value_path}.icon") if "icon" in values_map else None,
            color=_expect_button_color(values_map["color"], f"{value_path}.color") if "color" in values_map else None,
            sublabel=_expect_str(values_map["sublabel"], f"{value_path}.sublabel") if "sublabel" in values_map else None,
        )
    return result


def _validate_span(
    pos: tuple[int, int] | None,
    span: tuple[int, int] | None,
    columns: int,
    rows: int,
    path: str,
) -> None:
    if pos is None:
        return
    span_rows, span_cols = span or (1, 1)
    row, col = pos
    if row + span_rows - 1 > rows or col + span_cols - 1 > columns:
        raise ConfigError(path, f"pos {list(pos)} with span {[span_rows, span_cols]} exceeds grid {rows}x{columns}")


def _parse_buttons(raw_buttons: Any, page_path: str, seen: set[str]) -> tuple[Button, ...]:
    if not isinstance(raw_buttons, list):
        raise ConfigError(page_path, "expected a list of buttons")
    buttons: list[Button] = []
    for index, raw_button in enumerate(raw_buttons):
        path = f"{page_path}[{index}]"
        table = _expect_mapping(raw_button, path)
        _reject_unknown_keys(table, BUTTON_KEYS, path)
        button_id = _expect_str(table.get("id"), f"{path}.id")
        if button_id in seen:
            raise ConfigError(f"{path}.id", f"duplicate button id '{button_id}'")
        seen.add(button_id)
        label = _expect_str(table.get("label", button_id), f"{path}.label")
        if "action" not in table:
            raise ConfigError(f"{path}.action", "missing required 'action' table")
        action = _parse_action(table["action"], f"{path}.action")
        confirm = table.get("confirm")
        if confirm is not None and confirm not in CONFIRM_MODES:
            raise ConfigError(f"{path}.confirm", f"must be one of {', '.join(CONFIRM_MODES)}")
        notice = _expect_bool(table["notice"], f"{path}.notice") if "notice" in table else False
        if notice and not isinstance(action, (ShellAction, JustAction)):
            raise ConfigError(
                f"{path}.notice",
                "only a shell or just action produces output to show",
            )
        state = _parse_state(table["state"], f"{path}.state", action) if "state" in table else None
        appearance = _parse_appearance(table["appearance"], f"{path}.appearance") if "appearance" in table else {}
        pos = _position_pair(table["pos"], f"{path}.pos") if "pos" in table else None
        span = _position_pair(table["span"], f"{path}.span") if "span" in table else None
        buttons.append(
            Button(
                id=button_id,
                label=label,
                action=action,
                icon=_expect_str(table["icon"], f"{path}.icon") if "icon" in table else None,
                color=_expect_button_color(table["color"], f"{path}.color") if "color" in table else None,
                pos=pos,
                span=span,
                confirm=confirm,
                state=state,
                appearance=appearance,
                notice=notice,
            )
        )
    return tuple(buttons)


def _assign_positions(page: Page, page_path: str) -> Page:
    columns, rows = page.columns, page.rows
    grid: dict[tuple[int, int], str] = {}
    placed: list[Button] = []
    for index, button in enumerate(page.buttons):
        span_rows, span_cols = button.span or (1, 1)
        if button.pos is not None:
            _validate_span(button.pos, button.span, columns, rows, f"{page_path}[{index}]")
            row, col = button.pos
        else:
            row = col = None
            for candidate_row in range(1, rows + 1):
                for candidate_col in range(1, columns + 1):
                    cells = [
                        (candidate_row + dr, candidate_col + dc)
                        for dr in range(span_rows)
                        for dc in range(span_cols)
                    ]
                    if all(
                        1 <= r <= rows and 1 <= c <= columns and (r, c) not in grid
                        for r, c in cells
                    ):
                        row, col = candidate_row, candidate_col
                        break
                if row is not None:
                    break
            if row is None:
                raise ConfigError(f"{page_path}[{index}]", "does not fit in the page grid")
            button = replace(button, pos=(row, col), auto_pos=True)
        for dr in range(span_rows):
            for dc in range(span_cols):
                cell = (row + dr, col + dc)
                if cell in grid:
                    raise ConfigError(
                        f"{page_path}[{index}]",
                        f"overlaps '{grid[cell]}' at row {cell[0]}, column {cell[1]}",
                    )
                grid[cell] = button.id
        placed.append(button)
    if page.landscape is not None and page.landscape != (columns, rows):
        landscape_columns, landscape_rows = page.landscape
        for index, button in enumerate(placed):
            if button.auto_pos or button.pos is None:
                continue
            _validate_span(
                button.pos,
                button.span,
                landscape_columns,
                landscape_rows,
                f"{page_path}[{index}]",
            )
    return replace(page, buttons=tuple(placed))


def _parse_pages(raw_pages: Any, seen_buttons: set[str]) -> tuple[Page, ...]:
    if not isinstance(raw_pages, list) or not raw_pages:
        raise ConfigError("page", "at least one [[page]] is required")
    pages: list[Page] = []
    seen_pages: set[str] = set()
    for index, raw_page in enumerate(raw_pages):
        path = f"page[{index}]"
        table = _expect_mapping(raw_page, path)
        _reject_unknown_keys(table, PAGE_KEYS, path)
        page_id = _expect_str(table.get("id"), f"{path}.id")
        if page_id in seen_pages:
            raise ConfigError(f"{path}.id", f"duplicate page id '{page_id}'")
        if page_id in GENERATED_PAGE_IDS:
            raise ConfigError(
                f"{path}.id",
                f"'{page_id}' is a built-in page; pick another id",
            )
        seen_pages.add(page_id)
        landscape = None
        if "landscape" in table:
            landscape_raw = _expect_mapping(table["landscape"], f"{path}.landscape")
            _reject_unknown_keys(landscape_raw, LANDSCAPE_KEYS, f"{path}.landscape")
            landscape = (
                _expect_int(landscape_raw.get("columns"), f"{path}.landscape.columns", positive=True),
                _expect_int(landscape_raw.get("rows"), f"{path}.landscape.rows", positive=True),
            )
        page = Page(
            id=page_id,
            columns=_expect_int(table.get("columns", 4), f"{path}.columns", positive=True),
            rows=_expect_int(table.get("rows", 3), f"{path}.rows", positive=True),
            buttons=_parse_buttons(table.get("button", []), path, seen_buttons),
            landscape=landscape,
        )
        pages.append(page)

    for index, page in enumerate(pages):
        page_path = f"page[{index}]"
        pages[index] = _assign_positions(page, page_path)

    page_ids = {page.id for page in pages} | set(GENERATED_PAGE_IDS)
    for index, page in enumerate(pages):
        for button_index, button in enumerate(page.buttons):
            if isinstance(button.action, NavAction) and button.action.to not in (*NAV_KEYWORDS, *page_ids):
                raise ConfigError(
                    f"page[{index}][{button_index}].action.to",
                    f"unknown nav target '{button.action.to}'",
                )
    return tuple(pages)


def _parse_obs(raw_obs: Any) -> ObsIntegration:
    table = _expect_mapping(raw_obs, "integrations.obs")
    _reject_unknown_keys(table, OBS_KEYS, "integrations.obs")
    password = table.get("password")
    if password is not None:
        password = _expect_str(password, "integrations.obs.password")
    return ObsIntegration(
        host=_expect_str(table.get("host", "127.0.0.1"), "integrations.obs.host"),
        port=_expect_int(table.get("port", 4455), "integrations.obs.port", positive=True),
        password=password,
    )


def _expect_flavor_height(value: Any, path: str) -> float:
    height_percent = _expect_number(value, path, positive=True)
    if height_percent > FLAVOR_MAX_PERCENT:
        raise ConfigError(path, f"must be <= {FLAVOR_MAX_PERCENT}")
    return height_percent


def _expect_flavor_align(value: Any, path: str) -> str:
    if value not in FLAVOR_ALIGNMENTS:
        raise ConfigError(path, f"must be one of {', '.join(FLAVOR_ALIGNMENTS)}")
    return value


def _parse_flavor_placement(
    raw: Any,
    path: str,
    default_height: float = DEFAULT_FLAVOR_HEIGHT_PERCENT,
    fallback_align: str = DEFAULT_FLAVOR_ALIGN,
) -> FlavorPlacement:
    table = _expect_mapping(raw, path)
    _reject_unknown_keys(table, FLAVOR_PLACEMENT_KEYS, path)
    height_percent = _expect_flavor_height(
        table.get("height_percent", default_height), f"{path}.height_percent"
    )
    align = _expect_flavor_align(table.get("align", fallback_align), f"{path}.align")
    return FlavorPlacement(height_percent=height_percent, align=align)


def _parse_flavor_settings(table: dict[str, Any], path: str) -> FlavorSettings:
    """Build FlavorSettings from the [flavor] table: placement blocks and opacity."""
    portrait = FlavorPlacement()
    if "portrait" in table:
        portrait = _parse_flavor_placement(table["portrait"], f"{path}.portrait")
    landscape = FlavorPlacement(
        height_percent=DEFAULT_FLAVOR_LANDSCAPE_HEIGHT_PERCENT, align=portrait.align
    )
    if "landscape" in table:
        landscape = _parse_flavor_placement(
            table["landscape"],
            f"{path}.landscape",
            default_height=DEFAULT_FLAVOR_LANDSCAPE_HEIGHT_PERCENT,
            fallback_align=portrait.align,
        )
    opacity = _expect_number(table.get("opacity", 0.0), f"{path}.opacity")
    if opacity > FLAVOR_MAX_PERCENT:
        raise ConfigError(f"{path}.opacity", f"must be <= {FLAVOR_MAX_PERCENT}")
    return FlavorSettings(portrait=portrait, landscape=landscape, opacity=opacity)


def _parse_theme_file(raw: Any, name: str) -> Theme:
    """Parse one themes/<name>.toml document into a Theme."""
    path = f"theme '{name}'" if name else ""
    table = _expect_mapping(raw, path)
    _reject_unknown_keys(table, THEME_KEYS, path)
    colors = {
        field: _expect_color(table[field], f"{path}.{field}" if name else field)
        for field in THEME_COLOR_FIELDS
        if field in table
    }
    return Theme(name=name, **colors)


def _parse_theme_reference(raw: Any) -> str:
    table = _expect_mapping(raw, "theme")
    _reject_unknown_keys(table, {"name"}, "theme")
    name = _expect_str(table.get("name"), "theme.name")
    if not THEME_NAME.match(name):
        raise ConfigError("theme.name", "expected letters, digits, '-' or '_' (it names themes/<name>.toml)")
    return name


def load_theme(config_dir: Path, name: str) -> Theme:
    path = theme_path(config_dir, name)
    if not path.is_file():
        raise ConfigError("theme.name", f"no theme named '{name}' ({path} is missing)")
    try:
        with path.open("rb") as handle:
            raw = tomllib.load(handle)
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"themes/{path.name}", f"invalid TOML: {error}") from error
    return _parse_theme_file(raw, name)


def _parse_keypress_sound(raw: Any, config_dir: Path) -> KeypressSound:
    table = _expect_mapping(raw, "keypress-sound")
    _reject_unknown_keys(table, KEYPRESS_SOUND_KEYS, "keypress-sound")
    enabled = _expect_bool(table.get("enabled", True), "keypress-sound.enabled")
    folder = _expect_folder(
        table.get("folder", DEFAULT_KEYPRESS_SOUND_FOLDER), "keypress-sound.folder"
    )
    volume = _expect_number(
        table.get("volume", DEFAULT_KEYPRESS_SOUND_VOLUME), "keypress-sound.volume"
    )
    if volume > 1:
        raise ConfigError("keypress-sound.volume", "must be <= 1")
    files = tuple(sound_files(config_dir / folder))
    if enabled and not files:
        supported = ", ".join(sorted(SOUND_CONTENT_TYPES))
        raise ConfigError(
            "keypress-sound.folder",
            f"no sound files ({supported}) in '{folder}' ({config_dir / folder} is empty or missing)",
        )
    return KeypressSound(enabled=enabled, folder=folder, files=files, volume=volume)


def _parse_haptics(raw: Any) -> Haptics:
    table = _expect_mapping(raw, "haptics")
    _reject_unknown_keys(table, HAPTICS_KEYS, "haptics")
    enabled = _expect_bool(table.get("enabled", True), "haptics.enabled")
    duration_ms = _expect_int(
        table.get("duration_ms", DEFAULT_HAPTICS_DURATION_MS), "haptics.duration_ms", positive=True
    )
    if duration_ms > MAX_HAPTICS_DURATION_MS:
        raise ConfigError("haptics.duration_ms", f"must be <= {MAX_HAPTICS_DURATION_MS}")
    serial = table.get("serial", "")
    if not isinstance(serial, str):
        raise ConfigError("haptics.serial", "expected a string")
    bypass_settings = _expect_bool(table.get("bypass_settings", True), "haptics.bypass_settings")
    return Haptics(
        enabled=enabled,
        duration_ms=duration_ms,
        serial=serial,
        bypass_settings=bypass_settings,
    )


def _parse_config(raw: Any, config_path: Path) -> tuple[Config, list[str]]:
    warnings: list[str] = []
    table = _expect_mapping(raw, "")
    _reject_unknown_keys(table, CONFIG_KEYS, "")

    port = DEFAULT_PORT
    if "server" in table:
        server = _expect_mapping(table["server"], "server")
        _reject_unknown_keys(server, SERVER_KEYS, "server")
        port = _expect_int(server.get("port", DEFAULT_PORT), "server.port", positive=True)
        if port > 65535:
            raise ConfigError("server.port", "must be <= 65535")

    autolaunch = False
    if "tunnel" in table:
        tunnel = _expect_mapping(table["tunnel"], "tunnel")
        _reject_unknown_keys(tunnel, TUNNEL_KEYS, "tunnel")
        autolaunch = _expect_bool(tunnel.get("autolaunch", False), "tunnel.autolaunch")

    tray_enabled = True
    if "tray" in table:
        tray = _expect_mapping(table["tray"], "tray")
        _reject_unknown_keys(tray, TRAY_KEYS, "tray")
        tray_enabled = _expect_bool(tray.get("enabled", True), "tray.enabled")

    flavor_enabled = True
    flavor_cycle_seconds = 0.0
    flavor_folder = DEFAULT_FLAVOR_FOLDER
    flavor_settings = FlavorSettings()
    if "flavor" in table:
        flavor = _expect_mapping(table["flavor"], "flavor")
        _reject_unknown_keys(flavor, FLAVOR_CONFIG_KEYS, "flavor")
        flavor_enabled = _expect_bool(flavor.get("enabled", True), "flavor.enabled")
        flavor_cycle_seconds = _expect_number(
            flavor.get("cycle_seconds", 0.0), "flavor.cycle_seconds"
        )
        if flavor_cycle_seconds > FLAVOR_MAX_CYCLE_SECONDS:
            raise ConfigError(
                "flavor.cycle_seconds",
                f"must be <= {FLAVOR_MAX_CYCLE_SECONDS}",
            )
        flavor_folder = _expect_folder(
            flavor.get("folder", DEFAULT_FLAVOR_FOLDER), "flavor.folder"
        )
        flavor_settings = _parse_flavor_settings(flavor, "flavor")

    keypress_sound = KeypressSound()
    if "keypress-sound" in table:
        keypress_sound = _parse_keypress_sound(table["keypress-sound"], config_path.parent)

    haptics = Haptics()
    if "haptics" in table:
        haptics = _parse_haptics(table["haptics"])

    theme = Theme()
    if "theme" in table:
        theme = load_theme(config_path.parent, _parse_theme_reference(table["theme"]))

    obs: ObsIntegration | None = None
    if "integrations" in table:
        integrations = _expect_mapping(table["integrations"], "integrations")
        _reject_unknown_keys(integrations, INTEGRATION_NAMES, "integrations")
        if "obs" in integrations:
            obs = _parse_obs(integrations["obs"])

    pages = _parse_pages(table.get("page"), set())

    config = Config(
        port=port,
        tunnel_autolaunch=autolaunch,
        pages=pages,
        obs=obs,
        content_version="",
        tray_enabled=tray_enabled,
        theme=theme,
        flavor_enabled=flavor_enabled,
        flavor_cycle_seconds=flavor_cycle_seconds,
        flavor_folder=flavor_folder,
        flavor=flavor_settings,
        keypress_sound=keypress_sound,
        haptics=haptics,
    )
    config = replace(config, content_version=layout_version(config))

    assets_dir = config_path.parent / "assets"
    for page in pages:
        for button in page.buttons:
            icons = [button.icon] + [appearance.icon for appearance in button.appearance.values()]
            for icon in icons:
                if icon and "/" in icon and not (assets_dir / icon).is_file():
                    warnings.append(f"button '{button.id}': icon not found: {icon}")
    return config, warnings


def _read_toml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(path.name, f"invalid TOML: {error}") from error


def load_config(config_dir: Path | None = None) -> LoadResult:
    directory = Path(config_dir) if config_dir is not None else default_config_dir()
    config_path = directory / "config.toml"
    secrets_path = directory / "secrets.toml"
    if not config_path.is_file():
        return LoadResult(None, errors=[f"{config_path}: config file not found"])
    try:
        raw_secrets = _read_toml(secrets_path)
        raw_config = _read_toml(config_path)
        resolved = _resolve_secrets(raw_config, raw_secrets, "config")
        config, warnings = _parse_config(resolved, config_path)
        _validate_just_recipes(config, directory, warnings)
    except ConfigError as error:
        return LoadResult(None, errors=[str(error)])
    return LoadResult(config, errors=[], warnings=warnings)


def _referenced_just_recipes(config: Config) -> set[str]:
    recipes: set[str] = set()
    for button in config.buttons.values():
        if isinstance(button.action, JustAction):
            recipes.add(button.action.recipe)
        if isinstance(button.state, JustCheck):
            recipes.add(button.state.recipe)
    return recipes


def _validate_just_recipes(config: Config, directory: Path, warnings: list[str]) -> None:
    """A referenced recipe must exist in <config_dir>/justfile.

    `just` itself parses the file per press, so this is the only place a typo
    is caught up front. A missing just binary degrades to a warning.
    """
    recipes = _referenced_just_recipes(config)
    if not recipes:
        return
    justfile = directory / JUSTFILE_NAME
    if not justfile.is_file():
        raise ConfigError(
            JUSTFILE_NAME,
            f"not found, but buttons reference recipes: {', '.join(sorted(recipes))}",
        )
    available = just_recipe_names(justfile)
    if available is None:
        warnings.append(
            f"'{JUST_BINARY}' not found on PATH; justfile recipe validation skipped"
        )
        return
    missing = sorted(recipes - available)
    if missing:
        raise ConfigError(
            "config.toml",
            f"recipes not defined in {justfile}: {', '.join(missing)}",
        )


def just_recipe_names(justfile: Path) -> set[str] | None:
    """Recipe names defined in `justfile`, or None when `just` cannot answer.

    Also decides whether a built-in key that needs a recipe of its own appears
    at all: an install whose justfile predates the recipe simply does not get
    the key instead of a key that can only fail.
    """
    try:
        result = subprocess.run(
            [JUST_BINARY, "--summary", "--justfile", str(justfile)],
            capture_output=True,
            text=True,
            timeout=JUST_SUMMARY_TIMEOUT,
        )
    except FileNotFoundError:
        return None
    except subprocess.TimeoutExpired:
        raise ConfigError(JUSTFILE_NAME, f"'{JUST_BINARY} --summary' did not finish in time")
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip()
        raise ConfigError(JUSTFILE_NAME, f"'just --summary' failed: {detail}")
    return set(result.stdout.split())


def _section_bounds(lines: list[str], name: str) -> tuple[int, int] | None:
    """Line span of a top-level [name] table body, or None when there is none."""
    start = None
    for index, line in enumerate(lines):
        header = TABLE_HEADER.match(line)
        if not header:
            continue
        if start is not None:
            return start, index
        if header.group(1).strip() == name:
            start = index + 1
    return (start, len(lines)) if start is not None else None


def _rewrite_theme_table(body: list[str], assignment: str | None) -> list[str]:
    rewritten: list[str] = []
    placed = assignment is None
    for line in body:
        if not THEME_NAME_KEY.match(line):
            rewritten.append(line)
        elif not placed:
            rewritten.append(assignment)
            placed = True
    if not placed:
        rewritten.insert(0, assignment)
    return rewritten


def _edit_theme_text(text: str, name: str | None) -> str:
    """Set or clear [theme] name in config.toml, touching no other line."""
    lines = text.splitlines()
    assignment = f'name = "{name}"' if name is not None else None
    bounds = _section_bounds(lines, "theme")
    if bounds is not None:
        start, end = bounds
        body = _rewrite_theme_table(lines[start:end], assignment)
        headerless = assignment is None and not any(
            line.strip() and not line.lstrip().startswith("#") for line in body
        )
        lines[start:end] = body
        if headerless:
            del lines[start - 1]
    else:
        first_header = next(
            (index for index, line in enumerate(lines) if TABLE_HEADER.match(line)), len(lines)
        )
        inline = next(
            (index for index in range(first_header) if INLINE_THEME.match(lines[index])), None
        )
        if inline is not None:
            if assignment is None:
                del lines[inline]
            else:
                lines[inline] = f'theme = {{ {assignment} }}'
        elif assignment is not None:
            while lines and not lines[-1].strip():
                lines.pop()
            lines += ["", "[theme]", assignment]
    return "\n".join(lines) + "\n"


def _atomic_write_config_text(path: Path, text: str) -> None:
    handle = tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, prefix=".config-", suffix=".tmp", delete=False
    )
    try:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
        handle.close()
        os.chmod(handle.name, path.stat().st_mode & 0o7777)
        os.replace(handle.name, path)
    except BaseException:
        handle.close()
        with contextlib.suppress(OSError):
            os.unlink(handle.name)
        raise


def write_theme_name(config_dir: Path, name: str | None) -> None:
    """Point config.toml at a theme (or clear [theme] name) atomically."""
    path = config_dir / "config.toml"
    text = _edit_theme_text(path.read_text(encoding="utf-8"), name)
    try:
        parsed = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise ConfigError("config.toml", f"invalid TOML after theme change: {error}") from error
    theme = parsed.get("theme") or {}
    if theme.get("name") != name:
        raise ConfigError("config.toml", f"could not set [theme] name to '{name}'")
    _atomic_write_config_text(path, text)


def _edit_section_enabled(text: str, section: str, enabled: bool) -> str:
    """Set `enabled` inside [section], touching no other line; append the table
    when the config has none yet (a toggled-off section may have been deleted)."""
    lines = text.splitlines()
    assignment = f"enabled = {'true' if enabled else 'false'}"
    bounds = _section_bounds(lines, section)
    if bounds is not None:
        start, end = bounds
        rewritten: list[str] = []
        placed = False
        for line in lines[start:end]:
            if not ENABLED_KEY.match(line):
                rewritten.append(line)
            elif not placed:
                rewritten.append(assignment)
                placed = True
        if not placed:
            rewritten.insert(0, assignment)
        lines[start:end] = rewritten
    else:
        while lines and not lines[-1].strip():
            lines.pop()
        lines += ["", f"[{section}]", assignment]
    return "\n".join(lines) + "\n"


def write_section_enabled(config_dir: Path, section: str, enabled: bool) -> None:
    """Flip one [section] enabled flag in config.toml, atomically."""
    path = config_dir / "config.toml"
    text = _edit_section_enabled(text=path.read_text(encoding="utf-8"), section=section, enabled=enabled)
    try:
        parsed = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise ConfigError("config.toml", f"invalid TOML after [{section}] change: {error}") from error
    if (parsed.get(section) or {}).get("enabled") is not enabled:
        raise ConfigError("config.toml", f"could not set [{section}] enabled to {enabled}")
    _atomic_write_config_text(path, text)
