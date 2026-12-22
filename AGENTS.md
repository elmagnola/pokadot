# AGENTS.md: pokadot

A self-hosted, Stream Deck-style button panel. A Python server on the user's Arch Linux PC runs commands and tracks state. An Android phone is a thin touchscreen client (a PWA) that reaches the server over a USB `adb reverse` tunnel.

Read this file before writing code. **Fixed** means the user decided it; do not change it without asking. **Agent's call** means use judgement and record the result here. This file is the whole contract: goals, architecture, config, execution rules, frontend rules, ops, verification and gate. There is no separate milestone log; keep new findings in the section they belong to.

---

## 1. Goals and non-goals

**Goals:** a customizable phone button grid, ~90% running user-defined recipes from a justfile (`just` is the default runner; `type = "shell"` inline bash remains for one-offs); first-class OBS (obs-websocket v5) plus generic HTTP; stateful buttons whose look reflects live state (process, exit code, OBS recording/streaming/scene/mute, a tracked detached process); restyling by editing plain HTML/CSS/JS, never Python; an optional KDE system tray icon that can enable/disable the services, open the deck and config, and exit; designed for the user's **primary phone** with no root, unlocked bootloader or changed phone settings.

**Non-goals (v1):** no native app; no LAN/Wi-Fi exposure (§4); no accounts, login page or token-based authorization beyond the single local pairing secret (§4); no Home Assistant, MPD or other integrations (the §7 interface is the extension point); no text-entry macros (§10 on `ydotool`); no bundler, npm or framework; no pip, venv or Docker (§3). Project code never calls `sudo` or edits system files.

---

## 2. Environments

| | Development environment (you) | Target environment (user) |
|---|---|---|
| Machine | A Linux VM with full access, including sudo and package installation | The user's Arch Linux PC |
| Session | Probably no Wayland session, PipeWire, `ydotoold`, OBS or phone | Wayland, AMD GPU/CPU, PipeWire (+ PulseAudio compat), `ydotool`, user in `input` group |
| Phone | None | Modern Android, locked bootloader, USB debugging on, `adb` on the PC |

You develop and test in the VM; the product runs on the Arch PC. You **cannot** verify audio, keystroke injection, a real OBS, the phone, the USB tunnel, PWA installation or a real KDE tray host. Say so in every report (§12). In the VM, `sudo` and the package manager are for **test tooling only**. The project must not depend on anything beyond §3.

---

## 3. Dependencies and constraints (Fixed)

- **Language:** Python 3.11+. Stdlib `tomllib` for config.
- **Runtime:** `python` and `python-aiohttp` from the Arch repos. The system tray is a small compiled C++ binary linked against `dbus` (a base Arch package); it needs no Python D-Bus modules. Building it needs `g++` and `pkg-config` (both in `base-devel`). `just` (package `just`, verified on `extra` 1.59.0-1) is required: it is the default command runner and its recipes live in `<config_dir>/justfile`. No pip packages. The server, CLI and scripts are pure Python; the tray is the only compiled component.
- **No virtual environments.** The units run `/usr/bin/python3` directly.
- **No test suite.** The former stdlib `unittest` suite was removed from the project: there is no `tests/` directory and no gate command. Verification is manual (§11).
- **Icons:** `frontend/icons/icon.svg` is canonical (black strokes on transparent). `scripts/render-icons.sh` regenerates the committed `icon-32/48/192/512.png` from it with ImageMagick (`magick` or `convert`); rendering is build-time only; the runtime never needs an image tool.
- **File watching:** poll mtimes (about 1 s). No `watchdog`/`inotify`.
- **Frontend:** plain static HTML/CSS/JS served from disk. No build step.
- **Stale-frontend trap:** the server serves `<config_dir>/frontend/` and `pokadot init` never overwrites it. `frontend_sync.FRONTEND_FILES` (`app.js`, `index.html`, `theme.css`) drives both the staleness check and what `update-frontend` copies. After adding a frontend file, add it there too. Tell the user to run `pokadot update-frontend` (or destructive `init --reset-frontend`). A feature that "does nothing after a service restart" is usually this, not Python. The server warns at startup when the copy differs from the shipped defaults, `pokadot status` prints `frontend: stale (...)`, and `src/pokadot/frontend_sync.py` holds the comparison used by both. Never explain this a second time in another section; point here.
- Verify Arch package names with `pacman -Si` (or the VM equivalent) before documenting them.

---

## 4. Security model (Fixed)

The server executes shell commands, so a web page in the user's PC browser must not be able to trigger it.

1. **Bind `127.0.0.1` only.** Not configurable. `adb reverse` delivers phone traffic to PC loopback; nothing listens on the LAN.
2. **The client only ever sends a button ID.** Command strings, URLs, check commands and secrets live only on the PC in server config or generated server-side actions. They must never appear in an API response, SSE event, client-facing log line or frontend file.
3. **Host allowlist (anti DNS rebinding):** reject every request (all methods, including SSE and static files) whose `Host` is not `localhost:<port>` or `127.0.0.1:<port>` with 403.
4. **Origin allowlist (anti CSRF):** if `Origin` is present it must be `http://localhost:<port>` or `http://127.0.0.1:<port>`, else 403. Missing `Origin` is allowed.
5. **POST requires `Content-Type: application/json`** (else 415). The middleware strips every `Access-Control-*` header from responses and adds `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer` and `X-Frame-Options: DENY`.
6. **One pairing token, no accounts.** A random token in `<config_dir>/token` (mode 0600, empty file refuses to start) guards every `/api/*` route except the login route; static files stay public. `GET /api/login?token=…` compares with `hmac.compare_digest`, sets a year-long `HttpOnly`, `SameSite=Strict` cookie and redirects 303 to `/`. The CLI's `status` sends the cookie, `url` prints the login URL and `pair` sends it to Firefox for Android or Chrome on the phone through `adb shell` over stdin, so the token never enters the PC's process arguments. Rotating is cheap: delete the token, restart, pair each browser again.
7. **Auth limits (by design).** No protection against processes running as the user or root, nor against another `localhost` server a paired browser visits (cookies are not port-scoped), nor against a phone app listening on the forwarded port while the tunnel is down. Plain HTTP is not sufficient for LAN or Tailscale exposure.
8. Client errors are generic: `{"ok": false, "reason": "<short enum>"}`. Stderr and exception detail go to the server log only — with one deliberate exception: a button with `notice = true` (§6) carries its own command's clipped output to the client, because the user asked to read it.

---

## 5. Architecture

```
Phone (Chrome PWA)  --http://localhost:8765-->  adb reverse (USB)  -->  PC 127.0.0.1:8765
                                                                          pokadot (Python, aiohttp)
                                                                          |- config loader/validator + mtime hot-reload
                                                                          |- action executor (just | shell | http | obs)
                                                                          |- state engine (polling checks + OBS events)
                                                                          '- HTTP API + SSE + static frontend

KDE Plasma tray host  <--D-Bus session-->  pokadot-tray-bin (optional, separate user unit, C++)
                                            |- StatusNotifierItem + dbusmenu
                                            '- systemctl --user + xdg-open
```

### API

All paths are subject to §4. Every `/api/*` path except the login route also needs the pairing cookie (§4); static files stay public. Responses are JSON except SSE, the login redirect and static files.

| Method/path | Purpose |
|---|---|
| `GET /` and static files | The user-editable frontend from `<config_dir>/frontend/` (`no-store`) |
| `GET /api/login?token=…` | Pair a browser: check the token, set the `pokadot_auth` cookie (year-long, `HttpOnly`, `SameSite=Strict`, `no-store`) and 303 to `/`; 401 on a wrong token |
| `GET /assets/...` | Icons etc. from `<config_dir>/assets/` (`no-cache`); path traversal rejected |
| `GET /api/flavor/png` | `{"url": "/api/flavor/image/<name>", "cycle_seconds": <n>}` for a random sprite from the `[flavor] folder` (default `<config_dir>/flavor/`); `?exclude=<name>` skips one sprite; 404 when `[flavor] enabled = false`, no folder or no sprites |
| `GET /api/flavor/image/<name>` | Serve that sprite (only names present in the flavor folder, `.png`/`.gif`/`.webp` only, no separators); 404 otherwise |
| `GET /api/sound/<name>` | Serve a keypress clip from the `[keypress-sound] folder` (default `<config_dir>/sounds/keypress/`; `.ogg`/`.mp3`/`.m4a`/`.wav`/`.flac`, no separators, `no-cache`); 404 otherwise |
| `GET /api/layout` | Pages, buttons, appearance, theme, flavor placement, keypress sound and haptics. **Never** includes `run`, `url`, `headers`, `json`, `body`, `check`, the haptics `serial` or secrets |
| `GET /api/state` | Snapshot `{ "<button_id>": "on" \| "off" \| "unknown" }`; stateless buttons have no entry at all |
| `GET /api/events` | SSE stream (below) |
| `POST /api/press/<id>` | Execute the button's action. Body: `{}` |
| `GET /api/status` | `{ "clients": <int>, "version": "<layout hash>", "obs": "connected"\|"disconnected"\|"disabled", "states": { ... } }` for `pokadot status` |
| `GET /api/preferences` | `{ "theme" }` |
| `POST /api/preferences` | Body must be exactly `{ "key": "theme.name", "value": <theme name or "next"\|"prev"\|"reset"> }` → `{ "ok": true, ...settings }` or 400 `{"ok": false, "reason": "rejected"}`. A successful change rewrites `[theme] name` in `config.toml` |

**`POST /api/press/<id>`** returns HTTP 200 when the lookup succeeded: `{"ok": true}` or `{"ok": false, "reason": "failed" | "timeout" | "busy" | "unavailable"}`, plus three optional additions:
- `"states"`: current state of every **stateful** button, taken right after the action, so the client need not wait for a poll.
- `"state"`: this button's state when the server knows it without a check (`state_hint`): `tracked` after a detach (reads the live process group), and the current state on a `busy` refusal. Never a secret.
- `"notice"`: `{"title": "<button label>", "message": "<clipped command output>"}` when the button has `notice = true` (§6) and the action produced output. Only `just`/`shell` `wait` presses produce output.

Neither ever contains commands, URLs, check strings or secrets. Unknown ID 404; Host/Origin 403; wrong content type 415. `nav` buttons are handled **client-side** and never POSTed.

**Built-in Settings pages.** The server appends three generated pages to the
layout after the user's own: `settings` (Back, Edit Files and Themes, plus one
extra key when the justfile defines the recipe — see below), `settings-files`
(Back, config.toml and justfile), and `settings-themes` (the theme picker: one
key per installed theme plus Back to Settings). They are not `config.toml`
content; `GENERATED_PAGE_IDS` holds their ids, a user page may not reuse them
(§6) and a `nav` may target them. Theme-picker keys carry
`"control": "preference"`. The settings, files and themes grids are two columns
in portrait and six in landscape. `with_generated_pages` recomputes
`content_version` after appending them, so a server update that changes the
built-in pages makes an open client refetch the layout on reconnect instead of
keeping the old keys.

**The Settings Edit Files page.** Settings → Edit Files opens `settings-files`.
Its config.toml and justfile keys are fixed generated `shell` actions in
`detach` mode: `xdg-open <shell-quoted path>` under the server's `config_dir`.
They reuse `ActionRunner`, so presses return after spawning, a missing opener
reports `unavailable`, and children are reaped. Paths never come from requests;
the layout contains only opaque button IDs and labels, not commands or paths.
KDE's default application opens the files on the PC, with no editor UI or file
contents sent to the phone. Config saves use ordinary hot-reload; justfile edits
apply on the next press. The user explicitly limited this page to these two
files: theme selection stays in the better webapp picker, and there is no
Secrets key. This preserves the security contract instead of adding raw file
GET/PUT endpoints.

**The Settings ADB key.** When the justfile defines `phone-adb-mode-toggle`
(it ships with `examples/justfile`), the Settings page gains one extra key,
inserted between Edit Files and Themes: a `just` action with `notice = true`, a
40 s timeout and a `just` state check on `phone-adb-wireless` (10 s interval),
so the key lights while the phone is on Wi-Fi. Per-state appearance names the
active transport in the label ("Switch to Wireless Mode" / "Switch to USB
Mode") and repeats it in the `sublabel` read-out line ("CURRENT MODE: USB" /
"CURRENT MODE: WIRELESS"). An install whose justfile
predates the recipe does not get a key that can only fail; `settings_page()`
keeps the key when no justfile was read, because the recipe ships with the
example justfile. The press shows the recipe's step-by-step output in the
client's notice dialog (§8): unlike a theme change, this one has an outcome
the user has to read (and maybe a cable to unplug).

**SSE events** (`/api/events`):
- `snapshot`: on connect; `{"states": {...}, "version": "<layout hash>"}`.
- `state`: `{ "id": "<button_id>", "state": "on"|"off"|"unknown" }`, **only on change**.
- `layout`: `{ "version": "<hash>" }`; the client refetches `/api/layout`.
- `settings`: the `/api/preferences` payload, after a preference changed.
- A comment/keepalive every ~15 s (`SSE_KEEPALIVE_SECONDS`). The client reconnects automatically.
- The handler waits on an `asyncio.Event` set by `App.on_shutdown`, not a bare `sleep`, so a graceful shutdown closes every stream at once instead of holding `AppRunner.cleanup()` until the next keepalive write. Verified in the VM: with a client connected, `pokadot run` + Ctrl+C exits in ~0.03 s, where the bare `sleep` version hung for aiohttp's 60 s `shutdown_timeout`. SIGTERM is unaffected — the default handler kills the process immediately, so `systemctl --user restart` was never slow.

---

## 6. Config

Location: `$pokadot_CONFIG_DIR` (or `$POKADOT_CONFIG_DIR`) if set, else `~/.config/pokadot/`.

```
config.toml          # buttons, pages, integrations + which theme (safe to commit)
secrets.toml         # gitignored; referenced as ${secrets.name}
justfile             # recipe definitions; command buttons run these through just
scripts/<name>.sh    # bash scripts the shipped justfile recipes delegate to;
                     # play-sound.sh takes the clip path from a button's `args`
themes/<name>.toml   # the look: flat colour keys only (§6)
assets/icons/        # user icons (SVG preferred, PNG accepted)
frontend/            # user-editable copy of the default frontend
flavor/              # OPTIONAL: flavor-pet sprites (png/gif/webp), see §8; `[flavor] folder`
sounds/keypress/     # OPTIONAL: clips for [keypress-sound] (ogg/mp3/m4a/wav/flac); `[keypress-sound] folder`
sounds/              # OPTIONAL: clips for sound buttons (e.g. slam.ogg), any name
```

### Schema (Fixed contract between server and frontend)

```toml
[server]
port = 8765

[tunnel]
autolaunch = true                        # default true; see §9

[tray]
enabled = true                           # default true; see §7 tray

[theme]
name = "ep133"                           # applies themes/ep133.toml; never colours

[flavor]                                 # optional decoration, see §8
enabled = true
cycle_seconds = 0                        # 0 = one random pet per page load
folder = "flavor"                        # sprite folder, relative to the config dir
portrait = { height_percent = 15, align = "right" }
landscape = { height_percent = 85, align = "right" }

[keypress-sound]                         # optional; absent = off
enabled = true                           # default true when the table exists
folder = "sounds/keypress"               # clip folder, relative to the config dir
volume = 0.6                             # 0..1; default 0.6

[haptics]                                # optional; absent = off
enabled = true                           # default true when the table exists
duration_ms = 100                        # buzz length, 1..1000; default 100
serial = ""                              # adb device serial; empty = the default device
bypass_settings = true                   # `-f`: ignore silent, DND and haptic sliders

[integrations.obs]
host = "127.0.0.1"
port = 4455
password = "${secrets.obs_password}"

[[page]]
id = "home"                              # first page is the home page
columns = 4
rows = 3
landscape = { columns = 6, rows = 2 }    # optional

  [[page.button]]
  id = "airhorn"                         # globally unique; this is what the client sends
  label = "Airhorn"
  icon = "icons/horn.svg"                # path relative to assets/, or an emoji
  color = "#ffaa00"                      # optional
  action = { recipe = "play-airhorn", mode = "detach", on_repeat = "restart" }   # type = "just" is the default
  state = { check = "tracked" }

  [[page.button]]
  id = "adb-switch"
  label = "Wireless/USB"
  action = { recipe = "phone-adb-mode-toggle", timeout = 40 }
  state = { check = "just", recipe = "phone-adb-wireless", interval = 10 }
  notice = true                          # shell/just only; see Field reference

  [[page.button]]
  id = "rec"
  label = "Record"
  action = { type = "obs", request = "ToggleRecord" }
  state = { check = "obs", source = "recording" }
  confirm = "hold"                       # optional: "hold" | "double" (frontend UX guard only)
  [page.button.appearance.on]
  label = "STOP"
  color = "#cc0000"

  [[page.button]]
  id = "screenrec"
  label = "Screen rec"
  action = { type = "just", recipe = "start-recording", timeout = 10 }
  state = { check = "process", name = "wf-recorder", interval = 2 }

  [[page.button]]
  id = "hook"
  label = "Webhook"
  action = { type = "http", method = "POST", url = "http://127.0.0.1:9000/x", json = { a = 1 } }

  [[page.button]]
  id = "go-scenes"
  label = "Scenes ›"
  action = { type = "nav", to = "scenes" }   # or "back" | "home"
```

### Justfile (Fixed)

`<config_dir>/justfile`, copied there by `init` from `examples/justfile` (never
overwritten). Command buttons run named recipes from it through `just`, which
is read fresh on every press: recipe edits apply with no reload and there is no
justfile hot-reload path. Actions and checks never embed recipe text —
the config carries only the recipe name. A referenced recipe that is missing
(or a missing justfile, or a justfile that does not parse) is a load error,
validated via `just --summary --justfile` on every config load; a missing `just`
binary degrades to a warning. The justfile header must keep `set shell :=
["bash", "-o", "pipefail", "-cu"]` so recipes keep shell semantics equal to the
old inline `bash -c` runs.

The shipped justfile recipes are one-line wrappers around bash scripts in
`<config_dir>/scripts/` (`init` copies `examples/scripts/` there, never
overwriting). `just` runs with the justfile's directory as working directory,
so `@scripts/<name>.sh` resolves next to the justfile; the scripts carry their
own `#!/usr/bin/env bash` shebang and `set -uo pipefail`. Recipe names stay the
public contract in `config.toml`, so moving logic into a script never changes a
button. A recipe may declare a positional parameter (`play-sound file:`), and a
button passes its value through the action's `args` list; `actions.command_args`
appends those strings to the `just` argv (never through a shell), and the recipe
interpolates them with `{{quote(file)}}` so spaces and quotes stay in one
argument. Arg strings are config data: unknown keys and non-lists/non-strings
are load errors, NUL bytes are rejected, and they never reach `/api/layout`.
`just --summary` does not execute recipe bodies, so a missing script or wrong
arg count surfaces as a failed press (red flash), not a load error.

`just --quiet` (the invocation pokadot uses) suppresses the output of a
linewise recipe, so a recipe whose output must reach a `notice = true` dialog
(`phone-adb-mode-toggle`) uses a shebang body that `exec`s its script — a
shebang recipe is exec'd directly by just and keeps its stdout. Verified with
just 1.59.0.

### Theme file schema (Fixed)

`themes/<name>.toml`, selected by `[theme] name` in `config.toml`. Flat, no
`[theme]` table of its own, every key optional:

```toml
chassis = "#d5d6d8"                      # chassis base, and the PWA theme-color
chassis_shade = "#b8babc"                # chassis bottom shade
accent_live = "#9c4826"                  # live ring + top rail
accent_focus = "#2f6f6b"                 # armed/focus ring + bottom rail
accent_readout = "#e0c48a"               # LCD readout text
underglow = "#b07a5a"                    # bottom underglow: halo
underglow_core = "#e0c48a"               # bottom underglow: core
keycap = "#1f2124"                       # keycap colour when `color` is absent
keycap_pressed = "#63483c"               # colour the cap leans toward while pressed
on = "#cf8a5f"                           # active key: border + 14% fill wash
error = "#a83c34"                        # failed press flash
```

A theme file carries **colours only**. Flavor placement is not theme data: it
lives in `config.toml`'s top-level `[flavor]` block (Field reference below), so
a `[flavor]` table inside a theme file is an unknown-key error. (`name` is the
one tolerated extra key — ignored; the name always comes from the file name.)

### Field reference

**`[server]`**: `port` (int, default 8765); bind address fixed to `127.0.0.1`.

**`[tray]`**: `enabled` (bool, default true). True shows a KDE StatusNotifierItem; false keeps the tray helper running but `Passive`, so no icon. Not in the layout payload or version hash. Unknown keys are load errors (`tray.<key>`). The tray helper re-reads this file about once per second; an invalid edit is logged and the last good values stay in effect.

**`[theme]`**: exactly one key, `name` (required, `^[A-Za-z0-9_-]+$`, a bare file name with no separators). It selects `themes/<name>.toml`; a missing file is a load error naming the theme. Colours and flavor are **not** `config.toml` keys: one there is an unknown-key error telling the user to move it into the theme file (colours) or the `[flavor]` block (flavor). No aliases and no migration code by design.

**Theme file**: every key optional and role-named, so a new palette keeps its meaning: `chassis`/`chassis_shade`, `accent_live`/`accent_focus`/`accent_readout`, `underglow`/`underglow_core`, `keycap`/`keycap_pressed`, `on`/`error`. Colours are `#rgb`/`#rrggbb` (case-insensitive); anything else is a load error naming `theme '<name>'.<key>`. Only set keys reach `/api/layout["theme"]` (alongside `name`), and omitted keys keep the `theme.css` default. `keycap_pressed` is the flat fill a key takes while `.pressed`; its `theme.css` default is a 12% white mix over `--keycap`. `on` is the active-key signal (`.state-on` border plus a 14% fill wash over the key tint) and `error` is the failed-press flash background, which carries light `--text` lettering, so an error colour needs about 4.5:1 against `#eef0f2`. Every shipped theme sets both; a theme that omits them keeps the `theme.css` defaults (`#e0512e`/`#d64545`). **Keypress colours are per-theme and legible**: `keycap_pressed` is the cap mixed toward that palette's own signal (never a shared amber) and must keep the cap's existing ink readable, since the label colour does not change on press (target ≥ 4.5:1 against the ink the cap resolves to, and ≥ 1.6:1 against the cap so the press is visible); `on` is picked against the cap the key is painted on (target ≥ 4.5:1), so a pale-key theme gets a deep `on` and a dark-key theme a bright one. The armed/hold ring and `:focus-visible` outline are `--accent-focus` (themed), not a hardcoded accent. Every shipped theme's `keycap_pressed` and `on` are distinct values. The generative ramp inputs `keycap_rise`/`keycap_fall` (and the older `keycap_highlight`) were removed when the caps flattened — old theme files setting them must delete those lines. `glow`, `glow_speed`, `[glow_wash]`/`glow_colors` (the removed glow field), `titlebar`/`titlebar_text` and the pre-rename names (`background`, `ambient_rose`, `hearth`, `surface`, ...) are unknown-key errors. Everything here is in the layout `version` hash. Plain colours, safe to commit.

**`[flavor]`** (top-level in `config.toml`, `FLAVOR_CONFIG_KEYS`): `enabled` (bool, default true; false makes both flavor routes 404), `cycle_seconds` (number, default 0 = one random pet per page load, max 86400; >0 makes the client crossfade to another random sprite every N seconds, §8), `folder` (string, default `flavor`; a folder path relative to the config dir, so `folder = "pets"` reads `<config_dir>/pets/`; absolute paths, `..` and `~` are load errors, reported as `flavor.folder`; it stays server-side and is never in the layout payload), `opacity` (number, 0..100, default 0; `0 < n <= 100` sets the pet's CSS opacity to `n`%, so 0 leaves the stylesheet default, fully opaque), and the two symmetric placement blocks `portrait` and `landscape`, each with `height_percent` (percent of viewport height, `0 < n <= 100`, default 15; landscape defaults to 85) and `align` (`"left"`/`"right"`, default `"right"`; landscape's `align` falls back to portrait's). Both blocks are optional: `portrait = {}` is legal. Errors report as `flavor.portrait.<key>` / `flavor.landscape.<key>`. Fallbacks resolve at parse time, so `/api/layout["flavor"]` (a **top-level** payload key, not part of `theme`) always carries the complete `{"portrait": {...}, "landscape": {...}, "opacity": <n>}` block. In the version hash.

**`[keypress-sound]`**: `enabled` (bool, default true when the table exists; the table absent is off), `folder` (string, default `sounds/keypress`; a folder path relative to the config dir, absolute paths/`..`/`~` are load errors, reported as `keypress-sound.folder`), `volume` (0..1, default 0.6). The folder is scanned at load time for the bare names of the supported clips (`.ogg`/`.mp3`/`.m4a`/`.wav`/`.flac`, sorted); a folder that is missing or holds no clips is a load error while enabled, and ignored while disabled. Payload: `{"enabled": false}` or `{"enabled": true, "urls": ["/api/sound/<name>", ...], "volume"}` — the client picks one URL at random per press, so a single-clip folder keeps the old behaviour. The config poller also watches the folder's mtime, so dropping a clip in hot-reloads the deck with the new list. In the version hash.

**`[haptics]`** (`HAPTICS_KEYS`): `enabled` (bool, default true when the table exists), `duration_ms` (int, 1..1000, default 100), `serial` (string, default `""` = the adb default device; pins one phone when several are attached) and `bypass_settings` (bool, default true → the `-f` flag). Only `{"enabled"}` reaches `/api/layout["haptics"]` — `serial` stays server-side like every other device detail — and it is in the version hash. **The buzz is gated on `haptics.enabled` AND `keypress_sound.enabled`** (`haptics.haptics_enabled`, mirrored by the frontend's `hapticsEnabled()`): one switch silences the whole keypress cue, so a user who wants buzz without sound must change that gate, not the config. Unknown keys are load errors (`haptics.<key>`).

**`[[page]]`**: `id` (required, unique), `columns`, `rows` (positive ints), `landscape` (optional `{columns, rows}`). Pages draw no title and there is no header bar, so `title` is an unknown-key load error and the browser/PWA label is a fixed `pokadot`.

**`[[page.button]]`**
- `id` (required, **globally** unique across pages), `label`, `icon`, `color`. `color` (and an appearance `color`) is either a hex literal or **a theme colour name** — any of the eleven theme keys (`accent_live`, `accent_focus`, `accent_readout`, `on`, `error`, `chassis`, `chassis_shade`, `keycap`, `keycap_pressed`, `underglow`, `underglow_core`). A role name reaches the client as that token and `app.js` (`buttonColorValue`) writes `var(--<role>)` into `--button-color`, so the key follows the active palette and a theme change restyles it with no config edit; the ink switch resolves the var too. Anything else is a load error naming both forms. This is why a shipped state colour is written `color = "accent_live"`, never a fixed hex: a literal in `config.toml` outranks every theme.
- `pos = [row, col]` and `span = [rows, cols]` (optional). Buttons without `pos` auto-flow in config order into free cells; the server validates the portrait grid but does **not** serialize those computed positions, so the client lets CSS grid auto-place them in the active orientation (otherwise a portrait 4×3 auto-flow put the last keys in an implicit third row on a 6×2 landscape page, 28 px tall). `span` without `pos` is serialized alone and auto-flows as a spanning item. An explicit `pos`/`span` must fit both the portrait and the `landscape` grid; it is emitted for both orientations.
- `confirm` (`"hold"` | `"double"`): enforced by the frontend before POSTing.
- `notice` (bool, default false): **shell/just actions only** — a load error otherwise. When true, a `wait` press carries the command's clipped output (≤ 40 lines, ≤ 2000 chars) to the client as a `notice` object and the frontend shows it in a dismissable dialog (§8); an error-styled dialog when the press failed. Use it for commands whose output the user must read (the Settings ADB key is the shipped example). `detach` discards output, so `notice` on a detach button never shows anything.
- `action` (required) and `state` (optional).
- `[page.button.appearance.<state>]`: per-state overrides for `on`, `off`, `unknown`; keys `label`, `icon`, `color`, `sublabel` (a smaller, quieter second line under the label; the Settings ADB key uses it for `CURRENT MODE: …`). It must be a sub-table: TOML cannot extend the inline `state = {...}` table, so `[page.button.state.<state>]` is invalid.

**Actions**

| `type` | Fields | Success means |
|---|---|---|
| `just` (default; `type` may be omitted) | `recipe` (required, a recipe in `<config_dir>/justfile`), `args` (optional list of strings passed as positional arguments to that recipe), `mode` = `wait`\|`detach` (default `wait`), `timeout` seconds (default 10, `wait` only), `on_repeat` = `ignore`\|`restart`\|`parallel` (default `ignore`), `min_interval` seconds (default 0) | recipe exit 0 before timeout (`wait`); process spawned (`detach`) |
| `shell` | `run` (required inline bash), same fields as `just` | same as `just` |
| `http` | `url` (required), `method` (default `GET`), `headers`, exactly one of `json`/`body` (optional), `timeout` (default 10) | 2xx response |
| `obs` | `request` (required, an obs-websocket v5 request type), `data` (optional table) | `requestStatus.result == true` |
| `nav` | `to` = a page id \| `"back"` \| `"home"` \| `"settings"` | client-side only |
| `preference` | `set` = `"theme.name"`, `to` = a theme name or `"next"`/`"prev"`/`"reset"` | the change was validated and `[theme] name` in `config.toml` was rewritten |

`tray.enabled` is
a `config.toml` setting, not a preference: the deck cannot change it.

**State checks** (`state = {check = ...}`)

| `check` | Fields | `on` when |
|---|---|---|
| `tracked` | none; only valid with a `shell` or `just` action + `mode = "detach"` | the button's own detached process group is alive |
| `process` | exactly one of `name` (`pgrep -x`) or `pattern` (`pgrep -f`); `interval` | pgrep exits 0 |
| `command` | `run`, `interval`, `timeout` (default 2) | exit 0 |
| `just` | `recipe`, `interval`, `timeout` (default 2) | the recipe exits 0 |
| `obs` | `source` = `recording` \| `streaming` \| `scene:<name>` \| `mute:<input>` | OBS reports that condition; event-driven, no polling |

A button with no `state` is stateless.

### Validation rules (Fixed)

- **Unknown keys are a load error** naming the full key path. Every unknown key in a table is listed in one message, so a stale config is fixed in one pass instead of one key per restart.
- `${secrets.x}` resolves only inside string values. A missing secret is a load error. Secrets are never logged or serialized into API output.
- Duplicate page or button IDs, unknown `nav` targets, out-of-bounds or overlapping `pos`/`span`, and incompatible action/check pairs (e.g. `tracked` with a non-detach action) are load errors. `notice = true` on a non-shell/just action is a load error.
- A missing icon file is a **warning**, not an error.
- **Hot-reload:** poll `config.toml`, `secrets.toml` and the **active theme file** mtimes about once per second. Only the named theme is watched, so a shelf of themes costs nothing. Editing the theme, or repointing `[theme]` `name`, swaps the layout and restyles the deck without a restart. On change, load and validate. If valid, swap atomically and emit an SSE `layout` event. If invalid, **keep the last good config running** and log the error with its key path.

---

## 7. Execution, state and integrations

### Shell and just actions (Fixed)

- A `just` action spawns `just --quiet --justfile <config_dir>/justfile --working-directory <config_dir> <recipe>`; a `shell` action runs `bash -c "<run>"`. Both go through `asyncio.create_subprocess_exec` with `start_new_session=True`, so each action gets its own process group — recipe children join it and are killed with it. If the runner binary (`just`/`bash`) is missing the press reports `unavailable`.
- `wait`: await exit up to `timeout`. On timeout kill the process group (SIGTERM, then SIGKILL after about 1 s) and report `timeout`. Non-zero exit reports `failed`.
- `wait` captures stdout+stderr and clips them (`OUTPUT_LINE_LIMIT` 40 lines, `OUTPUT_CHAR_LIMIT` 2000 chars) into `PressResult.message`; a timeout carries `"timed out after <n>s"` when the command printed nothing. The message reaches the client **only** for `notice = true` buttons (§6); for every other button output stays in the log. `describe()` renders a one-line human summary (`just recipe '<name>'` or the inline command) for log lines.
- `detach`: spawn, return `ok` immediately, redirect stdio to `DEVNULL`, and reap the child in a background task so no zombies remain.
- `on_repeat`: `ignore` returns `busy` while a previous instance runs; `restart` kills the previous process group first; `parallel` always spawns.
- Presses of one button are serialized by a per-button lock, so `ignore` cannot be raced into two processes by a double tap.
- `min_interval` seconds: presses closer together are refused with `busy` and run nothing. Applies to `wait` and `detach`.
- A failed or timed-out press makes the client flash red (transient `.flash-error`, ~1.5 s). This is client-side feedback only and is not part of `/api/state`.
- Environment: units inherit the user manager's environment, which on the target already contains `WAYLAND_DISPLAY`, `DISPLAY`, `XDG_RUNTIME_DIR`. No `import-environment` step should be needed; `doctor` verifies this (§9).
- Every press is logged at INFO (`press <id> -> ok|failed|busy|timeout|unavailable`) and a detached action that exits non-zero is logged too, so `journalctl --user -u pokadot` answers "did the press arrive, and did the command work?". Just presses are logged as `just recipe '<name>'`, never with the recipe body. `detach` itself discards the command's stdout/stderr, so a `detach` button that fails silently needs its own redirect (see the dictation recipes in `examples/justfile`).

### State engine (Fixed)

- Default poll interval 1 s per button (`interval` overrides). **Deduplicate identical checks** across buttons: same type and full argument tuple run once per cycle and feed every button sharing them. `poller_index` must map `id(check)` for **every** button's check object, not just the first one seen, and `_buttons_for` resolves a poller through `poller_index`; matching by `button.state is poller.check` silently drops every duplicate button's state.
- Every check has a timeout (default 2 s). A hang or error yields `unknown` and must never stall the loop; checks run concurrently under `asyncio.wait_for`. The loop ticks every `LOOP_TICK_SECONDS` (0.25 s).
- Push over SSE **only when a state changes**.
- After a press, re-check the affected button at about 300 ms and 1 s (`POST_PRESS_RECHECK_DELAYS`) instead of waiting for the next poll. `tracked` and `obs` buttons get an immediate (0 s) first re-check. Each re-check resets that check's poll timer.
- A newer press supersedes an in-flight re-check for the same button (sequence fence), so a late answer cannot overwrite a fresher one.
- Poller lookup is a dict keyed by `id(check)` (`StateEngine.poller_index`: checks are plain dicts and unhashable), not a linear scan; re-checks use the same per-cycle evaluation budget as the loop (`_evaluation_budget`, floored at `MIN_EVALUATION_SECONDS`).
- `snapshot()` includes only buttons that **have** a state; a stateless button has no entry in any snapshot, so the client never paints a state on one.
- `obs` checks are fed by OBS events, not polling. State is `unknown` while OBS is disconnected. On config reload the engine calls `obs.watch(sources)` with the new set of OBS sources.
- `tracked` follows the button's **process group**, not the leader process, so a detached command that forks and exits stays `on` while its children live. Every action spawns with `start_new_session=True`, so the leader PID is the group id; the runner keeps no separate PGID table.
- A detach spawn forces `on` **only** for `tracked` buttons (`App._on_detach` checks the check type). A `detach` action with a `command`/`process` check must wait for its own check: forcing `on` there made the key flash on, off, on, because the 300 ms post-press re-check lands before the command has set up whatever it checks.

### Integrations

- **Interface (Agent's call on exact shape):** `src/pokadot/integrations/base.py` defines `IntegrationBase` and the `Integration` protocol: `start`, `stop`, `run_action` → `PressResult`, `subscribe_states(emit)`, optional `refresh()` and a `status` property. Register in `App._connect_integrations`. State pushes use `on`/`off`/`unknown`; failures return a short enum reason rather than raising.
- `obs` is a full integration (`integrations/obs.py`). `http` is a plain per-press `aiohttp` request inside `App.run_http`: it is stateless with no state sources, so an integration wrapper would add only indirection. This is a deliberate deviation.
- **OBS:** hand-rolled obs-websocket **v5** over `aiohttp` WebSocket. No extra dependency. Default port 4455. Opcodes 0/1/2/5/6/7; auth is `base64(sha256(base64(sha256(password + salt)) + challenge))`. Request/RequestResponse and Events. Subscribe to the Scenes, Inputs and Outputs intent groups only (high-volume events are ignored). Events: `RecordStateChanged`/`StreamStateChanged` (`outputActive`), `CurrentProgramSceneChanged` (`sceneName`), `InputMuteStateChanged` (`inputName`, `inputMuted`). Prime state with `GetRecordStatus`, `GetStreamStatus`, `GetCurrentProgramScene`, `GetInputMute`. Unknown request → `failed`; not connected → `unavailable`. Auto-reconnect with backoff. The protocol values above were verified against the official obs-websocket documentation; re-verify if you touch the client.

### System tray (optional)

- A **separate** user process (`src/tray/pokadot_tray.cpp`, compiled to `bin/pokadot-tray-bin`, run by `pokadot-tray.service`), not a child of the server. It must outlive unchecking the server, otherwise the icon disappears and cannot re-enable it. It is a small C++ executable linked directly against `libdbus-1`; there is no GLib, GObject, GI typelib or Python interpreter in the tray process. The binary is built by `scripts/build-tray.sh`; `bin/pokadot-tray` compiles it on first run or whenever the source is newer, then `exec`s it. The packaged install builds it at `makepkg` time and ships only the binary, so no compiler is needed at runtime.
- Owns `org.kde.StatusNotifierItem-<pid>-1`, exports `org.kde.StatusNotifierItem` at `/StatusNotifierItem` and `com.canonical.dbusmenu` at `/MenuBar`, and registers with `org.kde.StatusNotifierWatcher`. If the watcher is absent it retries every 5 s and re-registers on `NameOwnerChanged`. The main loop is `dbus_connection_read_write_dispatch` with a 100 ms slot; config is polled at 1 s and unit state at 2 s from the same loop.
- `Status` is `Active` when `[tray] enabled = true`, `Passive` when false; the helper stays registered either way so the setting is live. `IconPixmap` comes from the pre-generated `src/tray/tray_icons.h` (ARGB32 network order, from `icon-32.png`/`icon-48.png`); `IconName` is empty so hosts prefer the pixmaps. Left-click `Activate` does nothing (the former "open the deck" behavior is gone: the deck now requires pairing auth, so `xdg-open http://localhost:<port>` failed on the server itself).
- Menu: `Enabled` check item (id 1), separators, `Open config` (4), `Exit` (6). (id 3, the former `Open deck`, is retired.) The checkbox is on only when **both** `pokadot.service` and `pokadot-tunnel.service` are enabled and active; it is polled every 2 s. A click runs `systemctl --user enable --now` or `disable --now` for those two units in a forked child (bounded by a 30 s alarm) and refreshes the menu when it finishes. The tray unit is never touched by the checkbox.
- `Open config` runs `xdg-open <config_dir>/config.toml`, the same handler the deck's Edit Files keys use (the former `$VISUAL`/`$EDITOR`/editor chain is gone: a terminal editor such as `nano` cannot run without a tty, failed instantly and swallowed the fallback). `Exit` quits the tray process cleanly; the services keep running and `Restart=on-failure` does not restart a clean exit.
- The tray reads only `tray.enabled` from the config, via a minimal TOML line scanner that tracks the `[tray]` section, strips comments outside quotes and keeps last-good values on a bad edit. It never validates or exposes buttons, commands, URLs, checks or secrets, and it has no HTTP endpoint. **Regenerating the icon header:** after `scripts/render-icons.sh` changes the PNGs, run this one-off command from the repo root to refresh `src/tray/tray_icons.h` (it uses the former decoder logic; do not hand-edit the header):

  ```sh
  PYTHONPATH=src /usr/bin/python3 - <<'PY'
  import struct, zlib
  from pathlib import Path
  def pix(path):
      data = path.read_bytes(); pos = 8; w = h = ct = 0; raw = bytearray()
      while pos + 8 <= len(data):
          n = struct.unpack('>I', data[pos:pos+4])[0]; kind = data[pos+4:pos+8]
          body = data[pos+8:pos+8+n]; pos += 12+n
          if kind == b'IHDR': w, h, _, ct, _, _, _ = struct.unpack('>IIBBBBB', body)
          elif kind == b'IDAT': raw.extend(body)
          elif kind == b'IEND': break
      ch = 4 if ct == 6 else 3; stride = w*ch; rows = zlib.decompress(bytes(raw)); out = bytearray(w*h*4)
      prev = bytes(stride); p = 0
      for y in range(h):
          f = rows[p]; p += 1; row = bytearray(rows[p:p+stride]); p += stride
          for i in range(stride):
            a = row[i-ch] if i >= ch else 0; b = prev[i]; c = prev[i-ch] if i >= ch else 0
            if f == 1: row[i] = (row[i]+a) & 255
            elif f == 2: row[i] = (row[i]+b) & 255
            elif f == 3: row[i] = (row[i]+((a+b)>>1)) & 255
            elif f == 4:
              q = a+b-c; pa, pb, pc = abs(q-a), abs(q-b), abs(q-c)
              row[i] = (row[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
          for x in range(w):
            px = row[x*ch:x*ch+3]; out[(y*w+x)*4:(y*w+x)*4+4] = bytes((255 if ch == 3 else row[x*ch+3], *px))
          prev = bytes(row)
      return w, h, bytes(out)
  icons = [(n, pix(Path('frontend/icons')/n)) for n in ('icon-32.png','icon-48.png')]
  lines = ['/* Generated from frontend/icons/icon-32.png and icon-48.png.',
           ' * Regenerate with the command in AGENTS.md. ARGB32, network order. */',
           '#pragma once', '#include <stdint.h>',
           'struct TrayIcon { const char *name; int32_t width; int32_t height; const uint8_t *pixels; };', '']
  for name, (w,h,d) in icons:
      ident = 'tray_icon_'+name.split('-')[1].split('.')[0]
      lines.append(f'static const uint8_t {ident}[{len(d)}] = {{')
      for i in range(0,len(d),16): lines.append('  '+','.join(str(b) for b in d[i:i+16])+',')
      lines += ['};', '']
  lines += ['static const struct TrayIcon TRAY_ICONS[] = {']
  for name,(w,h,d) in icons:
      ident = 'tray_icon_'+name.split('-')[1].split('.')[0]
      lines.append(f'  {{"{name}", {w}, {h}, {ident}}},')
  lines += ['};', f'static const int TRAY_ICON_COUNT = {len(icons)};', '']
  Path('src/tray/tray_icons.h').write_text('\n'.join(lines))
  PY
  ```

---

## 8. Frontend (Fixed: plain static files, user-editable)

Shipped defaults live in the repo's `frontend/` and are copied to `<config_dir>/frontend/` by `pokadot init`; the server serves **only** the config-dir copy (§3).
Files: `index.html`, `app.js`, `theme.css`, `manifest.webmanifest`, `sw.js`, and the PWA icons.

- **No header bar.** No header, no page title, no `#page-title`: `index.html` goes straight from `<body>` to `<main id="deck">`, so the grid starts at the top and fills the viewport. The only top chrome is two fixed 2 px solid I/O-rail hairlines (`body::before` top `--accent-live`, `body::after` bottom `--accent-focus`). No JS, no timer, no per-frame layout; do not turn the rails back into a segmented gradient or an animated overlay, and never animate anything but `opacity`/`transform` for chrome (one-shot press feedback excepted): animating `background-color`/`box-shadow`/gradients restyles on the main thread every tick and pinned a software-WebRender Firefox at ~99% of a core. `prefers-reduced-motion` is honoured. Both rails are fixed, so neither costs the grid a row; do not reintroduce a bar or give them flow height. The printed `POKADOT` chassis mark was removed; do not add decorative fixed labels back.
- **Back is an ordinary grid button.** There is no floating chip: the user wires `action = { type = "nav", to = "back" }` into their own grid so every key looks the same. The back stack and the `back`/`home` targets are unchanged. Do not reintroduce a floating overlay control.
- **Layout:** CSS grid from `/api/layout`; per-page `columns`/`rows`; use `landscape` dimensions when the viewport is landscape; honor `pos`/`span` when the server sends them and otherwise let CSS auto-flow (the server deliberately omits auto-computed positions, §6).
- **Navigation:** `nav` buttons switch pages client-side with a back stack and `home`. `navigate()` returns early when the destination is already current, so a tap during a page swap cannot re-navigate or push duplicate back-stack entries. The last page id is persisted in `localStorage` (`pokadot.page`) and restored on boot, so reopening the PWA lands on the page you left; a denied storage area must never block rendering or navigation.
- **Press:** POST to `/api/press/<id>` with `Content-Type: application/json` (and `keepalive: true`). Apply `confirm` (`hold` ~600 ms, `double` second tap within ~2 s) before POSTing. Use `navigator.vibrate()` when available; feature-detect and fail silently, and gate it on `hapticsEnabled()` (layout `haptics.enabled` **and** `keypress_sound.enabled`, §6) so the config switch covers both engines. A key with `confirm` gets a small `hold`/`2×` badge (`.confirm-badge`), so a guarded key says so instead of looking like a dead tap.
- **One tap, one press, on press-down.** Every button fires on `pointerdown`, never on `click`: the key travels and the POST is sent the instant the finger lands, so a tap that is released off the key, cancelled by a gesture, or made while the network is busy still registers. `createPressFeedback()` owns the `.pressed` class: added synchronously on `pointerdown`, held for `MIN_PRESS_VISIBLE_MS` (~110 ms) after release so a flick still reads, and driven by `--press-duration` (70 ms) instead of `:active`. There is **no** pre-press debounce: a deliberate fast second tap is delivered.
- **Stray-press guards.** The browser dispatches the synthesized `click` for a touch at whatever element is under the finger when it lifts — after a page swap that is a button which never saw the `pointerdown`. So click suppression is **global** (`lastPointerPressAt`), not per element; a `click` with `event.detail === 0` (keyboard or scripted) still presses. Two timing guards back it up: `armPageSettle()` gives every action key a `PAGE_SETTLE_MS` (250 ms) deaf period after a page render or live layout reload (`nav` keys are exempt so back-and-forth stays instant), and each key ignores its own re-press for `POST_RELEASE_GUARD_MS` (150 ms) after its release, so fast repeated tapping on one key registers. A blocked press produces no travel and no request. Each pointer can press a button once (multi-touch works, one key cannot double-fire), and `.deck-button > *` has `pointer-events: none` with `touch-action: manipulation`. `hold` arms on `pointerdown` and fires after `CONFIRM_HOLD_MS`; `double` acts on the second tap, which must fall between `DOUBLE_CONFIRM_MIN_GAP_MS` (300 ms, so a bounce cannot confirm) and `CONFIRM_DOUBLE_MS` (2 s).
- **State:** render per-state appearance (`on`/`off`/`unknown`) from SSE. Flash `error` on a failed press. Buttons flagged `event_driven` in the layout (an `obs` check, where no poll will report the change) toggle optimistically **on the press itself**, before the request returns, and the pin is dropped by the first authoritative state (press response, SSE, or `/api/state`) or after `OPTIMISTIC_TTL_MS`; a failed press reverts the pin and flashes `error`. `applyAllStates` skips pinned buttons so a snapshot cannot undo a press in flight. Press responses are fenced by a per-button sequence number so a late reply cannot overwrite a fresher one, and each request aborts after `PRESS_REQUEST_TIMEOUT_MS` (30 s) so a stalled socket cannot pin a connection. The layout has no `has_state`: a button is stateful iff it has `event_driven` or a state from SSE/`/api/state`; keep `applyOptimisticToggle` and friends in sync with that rule. `applyButtonVisuals` owns the one switch: a stateful key gets a `state-<x>` class, a stateless key gets none. (Do not default the state to `"unknown"` when building a key; that painted an amber `state-unknown` on every stateless key.) Stateful keys expose `aria-pressed` (`mixed` for unknown); stateless keys omit it.
- **Notice dialog.** A press response with a `notice` object (§5) opens `#notice`: a flat keycap-coloured card (`role="dialog"`, `aria-modal`) with the button's label as title, the command output as body, and a Close button that takes focus. The card gets an `is-error` accent-live rim when the press failed. This is the only channel by which command output reaches the client, and it exists for `notice = true` keys only.
- **Boot error.** A failed initial layout fetch shows `#boot-error` (`role="alert"`) naming the error; the disconnect overlay stays for SSE drops. Both panels are soft-scrim overlays with one flat card, no backdrop blur (blur forces continuous re-compositing).
- **Styling:** `theme.css` is flat and paint-cheap on purpose: no gradients, no drop shadows, no glass. Caps are flat fills (`--button-tint` = the key's `--button-color` or `--keycap`) separated from the chassis by a 1 px hairline; press feedback is a fill change toward `--keycap-pressed`, state is a whole-key border/fill change (there is no corner LED); `transition` lists touch only `background-color`, `border-color` and `opacity`. The user restyles there and `app.js` must not hardcode colours (the `.light-cap` ink switch — app.js measures each cap's own luminance and flips lettering for pale caps, via `resolveColour` — is the recorded exception; its colour inputs always come from the theme). The eleven `[theme]` colour keys (§6) map in `THEME_PROPERTIES` to `--chassis`, `--chassis-shade`, `--accent-live`, `--accent-focus`, `--accent-readout`, `--underglow`, `--underglow-core`, `--keycap`, `--keycap-pressed`, `--on`, `--error`. An absent key removes the property so `theme.css` stays the fallback. The state signals (`on`, `error`) are theme keys: they keep their semantic roles, but each palette picks the hues that express them. `theme.css` carries no unthemed accent: the armed ring and the `:focus-visible` outline are `--accent-focus`, the same colour as the bottom rail. `underglow`/`underglow_core` survive in `:root` for theme compatibility but paint nothing. PWA `theme_color`/`background_color` and the manifest icons follow the palette.
- **Settings surface.** There is no floating settings sheet and no header: the
  built-in `settings` page is a plain grid of keys (Back, Edit Files, Themes,
  plus the ADB transport key when the justfile defines the recipe — §5), two
  columns in portrait and six in landscape (`page.landscape`). Edit Files opens
  the generated `settings-files` submenu with Back, config.toml and justfile.
  Its file keys are ordinary detached actions that open files in the PC's KDE
  default application; the phone receives no editor UI, command, path or file
  contents, and no frontend changes are needed. There is no theme-editor or
  Secrets key. There is no tray or services switch on the deck; `[tray] enabled`
  stays a `config.toml` edit. `settings-themes` is the picker itself: one `preference` key per
  installed theme plus Back, which returns to Settings through the ordinary back
  stack. Those picker keys are text-only `control-key` caps (dashed border,
  monospace read-out). No generated key uses an emoji. Each control renders a
  **live value** from `/api/preferences` (`controlLabel`) and is lit (`is-on`) when
  it reports the active theme; `refreshControlLabels` re-applies both after a
  preferences change or layout reload. The `preference` payload (`set`/`to`) makes the same rule work
  for a user's own `preference` key: it shows the live value, drops its
  configured icon (`applyButtonVisuals` skips icons on `.control-key`), and
  lights when it reports the active theme. On the Themes page the active theme
  key is the lit one; there are no cycle/reset keys. Opening a generated page
  refreshes its facts. A **long press in a bottom-corner deck gutter** opens Settings on
  a fresh install where no key is wired yet: it adds no overlay and steals no
  button press (the grid sits above and swallows it), and it is inert when the
  layout has no `settings` page.
- **Nav feedback:** a `nav` key never POSTs, so it has nothing to report. Its
  cap instead blinks to the pressed colour: `navPress` adds `.press-flash` on
  `pointerdown`, `theme.css` animates the cap toward `--keycap-pressed` and back
  over `--press-flash-duration` (180 ms, mirrored by `NAV_FLASH_MS`), and only
  then does `navigate()` swap the page. Without the delay the page render
  destroys the key before the pressed class can be seen. `bindPointerPress`
  still supplies `.pressed` travel, and the release guard keeps a second tap
  from queueing a second swap.
- **Live reload:** on SSE `layout`, refetch and re-render without a manual refresh (theme colours follow the same path).
- **Wake Lock:** request `navigator.wakeLock` while foregrounded; re-acquire on `visibilitychange`. Handle unsupported/denied gracefully. Never ask the user to change phone settings.
- **Disconnect:** when SSE drops, show a "disconnected, retrying" overlay and reconnect automatically (`RECONNECT_DELAY_MS` 1.5 s).
- **Service worker (`sw.js`):** minimal, for installability. **Network-first** for everything so frontend edits are never masked by a stale cache; the cache is only an offline fallback, and `/api/` requests bypass it entirely.
- **Icons:** `frontend/icons/icon.svg` is canonical and is the app/tray icon. `scripts/render-icons.sh` regenerates `icon-32.png`, `icon-48.png`, `icon-192.png` and `icon-512.png` from it; the tray uses 32/48 and the PWA manifest uses `icon.svg` plus 192/512. Never hand-edit the PNGs.
- **No secrets, commands or check strings** anywhere in frontend code.
- **Flavor pet:** the `[flavor] folder` (default `<config_dir>/flavor/`) may hold PNGs, animated GIFs or WebPs (names like `flavor/pngegg(1).png` are fine); `FLAVOR_CONTENT_TYPES` in `flavor.py` is the one place to add a format. The page asks `GET /api/flavor/png` **once per page load** (not on layout reloads) and shows the result in `#flavor-pet`. When the response carries `cycle_seconds > 0`, the client cycles on its own: every N seconds it refetches with `?exclude=<current name>` and crossfades (`FLAVOR_CROSSFADE_MS` 600 ms opacity fade); a failed cycle keeps the current pet. Size and side come from the layout's top-level `flavor` payload (§6), applied by `app.js` as `--flavor-pet-height` plus an `align-left` class. `flavorForViewport()` picks the `portrait`/`landscape` block from `isLandscapeViewport()`; `applyFlavorSettings()` runs again when orientation flips. CSS defaults (15vh, 85vh in landscape, right) only cover a payload without `flavor`. The sprite is fixed to the bottom corner (plus safe-area insets), `pointer-events: none`, `width: auto` (`object-fit: contain`). Missing folder, no sprites, `enabled = false` or a failed fetch leaves it hidden and silent. The repo root `flavor/` is the user's staging folder; `init` copies missing files into `<config_dir>/flavor/` (shipping `flavor/example.png` as a first-start sprite), and the server only reads the configured flavor folder.
- **Keypress sound:** the layout's `keypress_sound.urls` is a list of `/api/sound/<name>` URLs for the clips in the configured folder. `applyKeypressSound()` (called from `loadLayout`) fetches each clip once and decodes it into an in-memory `AudioBuffer` through the Web Audio API, rebuilding **only when the sound config really changes** (a signature over volume + URL list, `state.keypressSoundSignature`), so a layout reload keeps the decoded clips. `playKeypressSound()` picks a buffer at random and starts a one-shot `BufferSource` through a per-press gain node, so playback begins from decoded samples: no per-press fetch, no media-element startup cost, and overlapping taps each get their own source. The shared `AudioContext` is created lazily and `resume()`d inside the pointer/click handler — the autoplay policy only permits starting audio during a user gesture — and is resumed again on any later press while it is not running. A clip that fails to fetch or decode drops out of the rotation; a blocked or failed play never affects the press. `state.keypressAudio` is `null` whenever the cue is off.
- **Layer stack:** chassis 0, deck/buttons 1, flavor pet 3, overlays 10, notice dialog 11.
- Keep the DOM and JS simple and readable. A future agent edits these files directly.

---

## 9. CLI, tunnel, systemd, doctor

**Repo layout (Agent's call on details):**
```
src/pokadot/          server, config loader, state engine, integrations/
  auth.py             the pairing token file, constant-time compare and login URL
  theme_change.py     resolve a theme pick into the name config.toml should hold
  settings_page.py    the built-in Settings, Edit Files and Themes pages appended to the layout
  desktop.py          KDE/XDG launcher entries (toggle, uninstall)
  flavor.py           optional flavor-pet scan + /api/flavor routes
  keypress_sound.py   optional keypress clip scan + /api/sound route
  haptics.py          optional keypress buzz: `adb shell cmd vibrator_manager` on a press
  static.py           traversal-safe static serving; `serve_bare_file` is the shared
                      bare-name media route helper flavor.py and keypress_sound.py use
  frontend_sync.py    stale-frontend detection shared by the server and `pokadot status`
  cli.py              the `pokadot` CLI implementation
src/tray/            the compiled C++ tray process (see §7)
  pokadot_tray.cpp    StatusNotifierItem + dbusmenu over libdbus, config scan, icon pixmaps
  tray_icons.h        generated ARGB32 icon bytes (regenerate per §7)
  backup.py           config dir .tar.gz snapshot + manifest verification
  integrations/base.py  the integration interface (§7)
  integrations/obs.py   obs-websocket v5 client
SECURITY.md           threat model at the project root
backups/              dated snapshots of example configs kept by tooling; not read by code,
                      and not installed by the package
packaging/            PKGBUILD, pokadot.install, release.sh for Arch; builds from the
                      source tarball release.sh packs (see "Packaging" below)
examples/             config.toml (the one example config), justfile, secrets.toml.example,
                      themes/<name>.toml, scripts/<name>.sh (recipe scripts copied to
                      <config_dir>/scripts/)
flavor/               user staging sprites; `init` seeds <config_dir>/flavor/ from here
sounds/               slam.ogg staged for the example `play-sound` button; keypress/
                      holds the clips copied into the config dir
frontend/             default frontend files (icon.svg is the canonical icon)
scripts/              doctor.sh, tunnel.sh, lib.sh, render-icons.sh
systemd/              unit templates (server, tunnel, tray)
UPDATE.md           one-off runbook for a future agent with write access to the user's live
                    config dir: migrate its four per-clip sound scripts to the shared recipe
bin/pokadot         wrapper that sets PYTHONPATH; `start`/`stop`/`toggle`/`uninstall` are bash
                    subcommands (see below), everything else is the Python CLI
bin/pokadot-tray    wrapper that builds `bin/pokadot-tray-bin` on demand, then execs it
bin/pokadot-tray-bin  compiled C++ tray binary (generated, gitignored, not in the source tarball)
bin/pokadot start    one-step installer: `init` when config/units are missing, then enable + start
bin/pokadot stop     disable + stop all user services
bin/pokadot toggle   toggle services (start if stopped, stop if running)
bin/pokadot uninstall  stop, remove units and launchers, offer [y/N] to delete config
README.md           short user-facing overview (three paragraphs, links to docs/GUIDE.md)
docs/GUIDE.md       the full user guide: install, schema, justfile, themes, backup, packaging, tray
```

Every file under `src/pokadot/` is stdlib + `aiohttp`. `keypress_sound.py` imports `aiohttp` and `static.py` only inside `make_sound_routes()` so importing `config.py` (and every CLI command) does not load the HTTP stack — this keeps non-server processes small. The tray is not under `src/pokadot/`; it is C++ (§7). `bin/pokadot` sets `PYTHONPATH=src` and runs `/usr/bin/python3 -m pokadot.cli`. `--config-dir` is accepted before or after the subcommand (the wrapper strips a leading
`--config-dir PATH`/`--config-dir=PATH` and re-injects it, so the bash and Python subcommands
behave the same) and defaults to `$pokadot_CONFIG_DIR` or `~/.config/pokadot`. A bare
`pokadot --help` prints the bash service subcommands first, then the Python CLI help.

**Subcommands:** `init` builds the config dir from `examples/`, copies `frontend/`, copies `examples/justfile` to `<config_dir>/justfile` (never overwriting), copies `examples/scripts/` into `<config_dir>/scripts/` (never overwriting), copies `examples/themes/` into `<config_dir>/themes/` (never overwriting) and ensures the theme named in the config exists, copies missing files from the repo's `flavor/`, renders all three unit templates into `~/.config/systemd/user/` (repo path substituted; skipped for a unit that already exists in `/usr/lib/systemd/user`, which is how the package ships them), reports ADB and the phone's USB-debugging steps (prompting to install `android-tools` via pacman when `adb` is missing, and printing whether a device is connected and authorized), and prints next steps; it never enables/starts services or overwrites, except `--reset-frontend` on explicit request. New secrets files get mode 0600; existing ones are never chmodded. `run` starts the server (what the unit runs). `url` prints the `http://localhost:<port>/api/login?token=…` pairing URL plus browser instructions; `pair [--browser auto|firefox|chrome] [--package PACKAGE] [--serial SERIAL]` loads (or creates) the same token and feeds an `am start` VIEW command for that URL to `adb shell` over stdin, trying Firefox for Android then Chrome by explicit package so no other app can claim the URL and the token never enters the PC's process arguments (honors `ANDROID_SERIAL`); `--package` overrides the choice. `open` opens the plain deck URL in the desktop browser (`webbrowser`). `logs [-f] [-n COUNT]` reads all three user units from journald without a shell (default 80 lines). `status` queries `/api/status` with the pairing cookie and reports server/tunnel/clients/OBS plus `frontend: stale (...)`; a 401 is reported as an unpaired server. `validate` loads and validates the config, reporting a missing theme or a bad theme key with its full path. `haptics [--duration MS]` loads the config, prints the gate, `duration_ms`, `serial`, `bypass_settings` and the exact adb argv, then fires one buzz and prints the adb result (`--duration` overrides the config value for calibration). `themes` lists the installed theme files and marks the one `[theme] name` selects with `*`, failing when the configured theme is missing. `doctor` runs `scripts/doctor.sh` and forwards `--config-dir`. `desktop` (or `desktop --remove`) installs or deletes the two KDE/XDG launcher entries (toggle, uninstall), baked with absolute repo paths; `init` also runs it, and moving the checkout means re-running it. A packaged install ships the same entries in `/usr/share/applications` (and the icon in `/usr/share/icons/hicolor/192x192/apps`), which `desktop.py` detects and leaves to pacman. `update-frontend` backs up the whole frontend to `<config_dir>/frontend.bak-<timestamp>` (numeric suffix on collisions), copies `app.js`/`index.html`/`theme.css` (`FRONTEND_FILES`) that differ from the shipped defaults, copies any shipped `icons/` file the config dir lacks, and reminds the user to fully reopen the PWA. `backup-config [OUTPUT]` packs the whole config dir (config.toml, secrets.toml, themes/, flavor/, sounds/, justfile, scripts/, frontend/, assets/) into a .tar.gz in the cwd — `pokadot-backup-<host>-<timestamp>.tar.gz` by default — skipping `frontend.bak-*` copies, `__pycache__`/`.pyc` and the `token` file, with mode 0600 because secrets.toml is inside, plus a root `pokadot-backup.toml` manifest (format, version 1, created, host, config_dir, includes_secrets and a sha256 + size per file). `restore-config ARCHIVE [--yes]` verifies the manifest and every checksum first and refuses a missing, malformed or mismatching manifest, an unlisted member, a non-regular file, or any path that would escape the config dir; when the config dir already has files it asks `Overwrite with the backup? [y/N]` unless `--yes` is given, then overwrites matching files and leaves unrelated ones alone, restoring secrets.toml and any token from an older archive as 0600. `backup.py` holds the archive logic; the manifest and the hash check are the integrity gate.

**`bin/pokadot start` / `stop` / `toggle` / `uninstall`** (plain bash, sharing `scripts/lib.sh`): `start` is the one-step installer: when `config.toml` or any unit file is missing it runs `init` (never overwriting), then validates the config (printing every load error before anything is started), then `daemon-reload` + `pokadot_start_units`, which enables and starts each unit **independently**. A failing unit must not prevent the others — a broken server still leaves the tray running — so the helper collects failures, the script prints the failed unit names plus a `journalctl` hint and exits non-zero, and it only prints `pokadot is running` when all three came up. `stop` disables the services (`pokadot_stop_units`) and runs `systemctl --user daemon-reload`; it does not delete the config. `uninstall` (there is no separate `bin/pokadot-uninstall` script any more) asks `Delete pokadot config data in <dir>? [y/N]` (default keep, non-interactive keeps; `--purge`/`--keep-config` skip the prompt), then stops the services, deletes the unit files, runs `systemctl --user daemon-reload`, deletes the launcher entries (through `bin/pokadot desktop --remove`, so the launcher file list lives only in `desktop.py`), then deletes the config if confirmed; it is safe when nothing is installed. All accept `--config-dir`/`$POKADOT_CONFIG_DIR`; none touch the repo or remove packages. When the server cannot bind its port it logs one line naming the address and exits 2 instead of a traceback.

**Tunnel (`scripts/tunnel.sh` + `pokadot-tunnel.service`):** loop that waits for a device, applies `adb reverse tcp:PORT tcp:PORT` idempotently, waits for disconnect, repeats. Survives unplug, phone reboot and `adb kill-server`; honors `ANDROID_SERIAL`; reads PORT through the Python config code, not by parsing TOML in shell. It picks one transport per pass — Wi-Fi when there is one (the phone is off the cable), otherwise USB — so a mode switch (`phone-adb-mode-toggle`) changes the answer and the next pass follows it without a service restart. **Auto-launch is ON by default** (the user asked for the deck to open on the phone when the cable is plugged in; set `[tunnel] autolaunch = false` to stop it). With `[tunnel] autolaunch = true` the script runs `adb shell am start -a android.intent.action.VIEW -d http://localhost:PORT`, which resolves to the phone's default browser; the PWA cannot launch itself. It deliberately opens the plain URL, not the login URL: a paired browser already has the cookie and the token must not be handed to the tunnel's autolaunch. On a fresh install the page shows the not-paired message until `pokadot pair` is run. Do not interfere with `scrcpy`.

**Units:** all three are user units, `After=graphical-session.target`, `PartOf=graphical-session.target`, `Restart=on-failure`. The server and tunnel use `ExecStart=/usr/bin/python3 ...` with `PYTHONPATH=@REPO_ROOT@/src` substituted at render time; the tray uses `ExecStart=@REPO_ROOT@/bin/pokadot-tray-bin`. `bin/pokadot start` renders and enables them on first run. `pokadot-tray.service` also sets `StartLimitIntervalSec=60`/`StartLimitBurst=5` so a missing optional dependency cannot loop forever.

**Packaging (`packaging/`):** `PKGBUILD`, `pokadot.install` and `release.sh`. The package is `arch=(x86_64)` (it ships a compiled tray binary), `depends` = `python`, `python-aiohttp`, `just`, `android-tools`, `dbus`, `makedepends` = `gcc`, `pkgconf`, `optdepends` = `pipewire`, `libnotify`, `ydotool`, `qt6-tools`. `build()` runs `scripts/build-tray.sh` in `$srcdir`; `package()` ships the resulting `bin/pokadot-tray-bin` and deletes `src/tray/` from the installed tree so the wrapper never rebuilds at runtime. **`source=("${pkgname}-${pkgver}.tar.gz")` with a real `sha256sums`** — the build never reads the checkout, so the package is reproducible from the tarball alone. The version has one home: `__version__` in `src/pokadot/__init__.py` (also printed by `pokadot --version`). `packaging/release.sh` is the one command after any edit: it reads `__version__`, writes `pkgver`/`pkgrel` into the PKGBUILD (`--bump major|minor|patch` bumps `__version__` first and resets pkgrel to 1; `--rel N` sets pkgrel for a packaging-only change), packs the checkout into `packaging/pokadot-<pkgver>.tar.gz` (excluding `packaging/`, `backups/`, `.git`, `__pycache__`, `*.pyc`; `--sort=name --owner=0 --group=0 --numeric-owner`, `gzip -n`, prefix `pokadot-<pkgver>/`), prunes older source tarballs/src packages, runs `updpkgsums` (a `'SKIP'` placeholder is written first because updpkgsums rejects an empty array), writes `.SRCINFO` (`makepkg --printsrcinfo`) and emits the distributable bundle `pokadot-<pkgver>-<pkgrel>.src.tar.gz` (`makepkg --source`: PKGBUILD + .SRCINFO + .install + source tarball). `--build` also runs `makepkg -f` and leaves the `.pkg.tar.zst`; `makepkg -si` installs it. For an external/AUR upload, point `source` at a release URL (a commented line in the PKGBUILD shows the form) and rerun `updpkgsums`. `release.sh` never touches the user's `~/.config/pokadot` or the built packages of earlier versions.

`package()` copies from `$srcdir/pokadot-$pkgver`: the tree to `/usr/lib/pokadot`, the three units **rendered against `/usr/lib/pokadot`** into `/usr/lib/systemd/user/`, the two launchers into `/usr/share/applications/` and the icon into `/usr/share/icons/hicolor/192x192/apps/`, plus `/usr/bin/pokadot` and `/usr/bin/pokadot-tray` as symlinks into `/usr/lib/pokadot/bin/` (`bin/pokadot` and `bin/pokadot-tray` resolve symlinks with `readlink -f` before deriving `repo_root`). Nothing is written to a user's home at install time: pacman runs as root and the config, units and services belong to the user who runs `pokadot start`. The `.install` script only prints: `post_install` gives the `pokadot start`/`validate`/`doctor`/`url` sequence plus the ADB and USB-debugging steps, `post_upgrade` reminds the user to restart the units and run `update-frontend`, `pre_remove`/`post_remove` tell the user to run `pokadot uninstall [--purge]` and how to remove leftover user units. Clean-removal hygiene: the packaged units and launchers live in pacman-owned directories, `init` skips rendering a unit or writing a launcher when the packaged one exists (`SYSTEM_UNIT_DIR` in `cli.py`, `SYSTEM_APPLICATIONS_DIR`/`SYSTEM_ICON_DIR` in `desktop.py`), `scripts/lib.sh`'s `pokadot_unit_installed` accepts a unit in `/usr/lib/systemd/user`, and `pokadot uninstall` ends with `sudo pacman -R pokadot` when it ran from `/usr/lib/pokadot`. `backups/` and the checkout-only tooling are not packaged.

**`scripts/doctor.sh`** (targets the Arch PC; in the VM it reports findings without failing for impossible checks): session type and `WAYLAND_DISPLAY`/`DISPLAY`/`XDG_RUNTIME_DIR`/`DBUS_SESSION_BUS_ADDRESS` in `systemctl --user show-environment`; `ydotool` installed, `ydotool.service` running and the user in `input` *in the current session* (`id`; needs re-login); `/dev/uinput` permissions; `pw-play` (or `paplay`); `just` on PATH; `adb` present and device authorized; Python ≥ 3.11 and `aiohttp` importable; tray binary present or buildable from source and the tray unit enabled/running when `[tray] enabled = true`; config validates; server listening and tunnel mapping present. Prints actionable fixes, never applies them.

---

## 10. Host notes for example buttons

- **Sounds:** the one `play-sound file:` recipe delegates to `scripts/play-sound.sh <clip>` (PipeWire `pw-play`, `paplay` fallback). A button passes the clip path in `args = ["sounds/slam.ogg"]`; adding a clip needs another button, not another script or recipe. The script keeps the path relative to the config dir and accepts ogg/mp3/m4a/wav/flac. Routing sound into OBS needs a virtual sink in the user's audio setup; document it, do not automate it.
- **Keystrokes:** `ydotool` only; `wtype` is not used. Raw keycodes, layout-dependent: hotkeys and macros, not arbitrary text. Needs `ydotoold`. **Verified:** the Arch `ydotool` package (`extra`, 1.0.4-3) ships `/usr/lib/systemd/user/ydotool.service` running `/usr/bin/ydotoold`, so `systemctl --user enable --now ydotool.service` is enough; the user must also be in `input` (fresh login). Example Ctrl+C: `ydotool key 29:1 46:1 46:0 29:0`.
- **OBS via CLI:** `obs-cmd` is optional and not a dependency; the built-in `obs` action is preferred.
- **Microphone mute (KDE):** the `mic-mute` recipe fires KDE's global shortcut — `qdbus6 org.kde.kglobalaccel /component/kmix invokeShortcut "mic_mute"`, with a `|| qdbus ...` fallback for Plasma 5. **Verified (Plasma 6.8.1 + PipeWire):** the `kmix` component and `mic_mute` exist, invoking it toggles the default source mute, and `qdbus` is absent on Plasma 6 (only `qdbus6` from `qt6-tools`), hence the order. State is the `mic-muted` recipe (`pactl get-source-mute @DEFAULT_SOURCE@ | grep -q yes`), so `on` means **muted** and the button follows mutes made anywhere.
- **Screen recording (gsr-ui):** the `gsr-toggle`/`gsr-region`/`gsr-recording` recipes drive `gsr-ui` (`gpu-screen-recorder-ui`) through `gsr-ui-cli` over its abstract unix socket, so the window need not be open (`gsr-ui launch-daemon` as a service). **Verified (source 1.15.0):** `gsr-ui-cli` has no query command; `status` only says whether gsr-ui is alive. Recording is detected on the recorder child: while recording its argv carries `-o <save dir>/Video_<date>.<ext>` (`Overlay.cpp` hardcodes the `Video_` prefix), while replay (`-o <dir>`, `-r <seconds>`) and stream (`-o <url>`) do not, so the `gsr-recording` recipe (`pgrep -af "gpu-screen-record[e]r" | grep -qE -- "-o .*Video_"`) is on for recording only. The bracket stops `pgrep` matching the recipe's own `bash -c` line (a plain `pgrep -f` self-matches and reads `on` forever). The `gsr-toggle` press runs the same test and calls `start-record`/`stop-record`, so a stale cached state cannot start a second recording or stop the wrong one. Pause (`SIGUSR2`) keeps the process alive, so the button stays `on`. Known gap: a recording started *inside* a replay session reuses the replay process (no `Video_`), so the button reads `off` and its press is ignored by gsr-ui; replay users should use gsr-ui hotkeys. `gpu-screen-recorder` must be installed; missing `gsr-ui-cli` makes the press `failed` (red flash).
- **Voice dictation:** the `dictate-clip`/`dictate-note` recipes toggle a recording session through `~/Scripts/utility/__voice-copy-*.sh` and are `mode = "detach"` (the stop press spends a long time transcribing). Each recipe gets its own `STATE_DIR` under `$XDG_RUNTIME_DIR/dictate/`, so the two sessions are independent; the `*-active` state checks confirm the recorded pid is still writing `capture.wav` in that dir (the pid file alone is stale after a crash or a recycled pid). Recipes run from the user unit, which does not source shell profiles: exported variables belong in the unit (`systemctl --user set-environment`) or inline. `detach` discards stderr, so the recipes redirect it to `<STATE_DIR>/pokadot.log` and raise a `notify-send` on failure.
- **ADB wireless mode:** the `phone-adb-mode-toggle` recipe alternates the phone between ADB-over-USB and ADB-over-Wi-Fi (`adb usb` / `adb tcpip 5555` + `adb connect`), waits for the new transport to **hold** a few consecutive checks before reporting success (a landing that dies mid-restart does not count), and re-applies `adb reverse` on the new transport. It does **not** restart `pokadot-tunnel.service`. That restart was the original failure: adb itself runs as a child in the tunnel unit's cgroup, so a restart kills the adb server, drops the Wi-Fi connection it had just made and leaves only USB. `scripts/tunnel.sh` already follows a transport that disappears and comes back on the other link. Tunables: `POKADOT_ADB_PORT` (default 5555), `POKADOT_ADB_SERIAL` (pin one phone), `POKADOT_PORT` (deck port, else read from config.toml, else 8765). The Settings key that runs it sets `notice = true`, so the client shows the step-by-step output in a dialog. **Verified on a real phone:** after the switch the Wi-Fi transport held, the running tunnel moved from USB to Wi-Fi and reapplied the mapping on its own, the deck still worked with the USB cable unplugged (HTTP 200 over Wi-Fi), and switching back with the cable replugged returned to USB with the same tunnel PID.

---

## 11. Verification (no automated suite)

The project has **no test suite**: the former stdlib `unittest` suite was removed, there is no `tests/` directory and no gate command.

Verification is manual:

1. `./bin/pokadot validate` — config loads, every error named with its key path.
2. `./bin/pokadot doctor` — environment findings (label expected VM failures: `adb` absent, `ydotool.service` inactive, no config dir, nothing listening).
3. Foreground smoke: `./bin/pokadot run` (or `--config-dir` throwaway), then curl `/api/layout`, `/api/state`, `POST /api/press/<id>`, and open the deck in a browser: grid renders, presses work, states follow, hot-reload swaps the layout.
4. Tray smoke: `./scripts/build-tray.sh` compiles cleanly; `./bin/pokadot-tray --config-dir <throwaway>` registers with the session watcher, and `gdbus`/`dbus-send` read back the SNI properties and the dbusmenu tree; a config edit flips `Status` within a second.
5. The manual check list in §12 for anything needing the real PC, phone or tray.

If an automated suite is ever reintroduced, the rules that applied to the old one still hold: hermetic (throwaway config dir under `$TMPDIR` via `pokadot_CONFIG_DIR`, harmless commands only, never the real `~/.config/pokadot/`, `ydotool`, `adb`, `systemctl`, OBS or the session D-Bus); a fake in-process obs-websocket server for the OBS client; a private `dbus-daemon` + fake StatusNotifierWatcher and a fake `systemctl` for the tray and the bash subcommands; a headless browser for frontend smoke.

---

## 12. Build order and gate

Build in this order; each step ends with the gate below. Gate reports are chat messages, not files: there is no milestone log to maintain.

1. Scaffold + config: repo layout, loader, validator, secrets.
2. Server core: static serving, security middleware, `/api/layout`, `/api/press` with shell semantics.
3. State engine + SSE: polling, dedupe, change-only events, `/api/status`.
4. Frontend: grid, pages, nav, confirm, haptics, state/error, wake lock, disconnect overlay, manifest/service worker, `theme.css`.
5. Hot-reload with live layout push (including adding/removing `[integrations.obs]` at runtime).
6. Integrations: interface, `http`, `obs`.
7. Ops: CLI, tunnel, units, `doctor.sh`, README, example config.
8. Frontend smoke check in a browser.
9. System tray: `[tray]`, tray unit, compiled C++ StatusNotifierItem + dbusmenu, icon header regeneration.

**Gate report after each change:**
1. `./bin/pokadot validate` result, and `scripts/doctor.sh` output (labeling expected VM failures).
2. A manual smoke check of what changed (foreground `run` + curl/browser, §11).
3. What changed and every **deviation from this file**, with reasons. Do not deviate silently; record the deviation in the relevant section here.
4. A manual check list for real hardware.

**As built:** all nine steps are complete. Later additions: role-based theme colour names, a **theming engine** — colours moved out of `config.toml` into `themes/<name>.toml`, selected by `[theme] name`, hot-reloaded, with a `pokadot themes` subcommand (§6, §8, §9) — a themeable **pressed-state colour** (`keycap_pressed`, §6, §8) — flavor moved out of theme files into the top-level `[flavor]` config block with `enabled`/`cycle_seconds` and client-side cycling (§6, §8) — `bin/pokadot start`/`stop`/`uninstall` replacing the standalone scripts (§9) — a prompt SSE shutdown (§5) — the built-in Settings/Themes pages with the ADB transport key (§5) — `notice = true` button output dialogs (§6, §8) — `pokadot open`/`logs` (§9). `doctor.sh` in the VM reports 1 expected failure (`adb` absent) and 4 expected warnings (`ydotool.service` not running, no config dir, tray setting unknown, nothing listening on 8765). The real Plasma session in the VM registered the tray with the live `org.kde.StatusNotifierWatcher`, and its SNI properties and dbusmenu layout were read back over D-Bus.

**Regression found after the theme rename (fixed):** an existing `config.toml` still using the old theme names (`background`, `ambient_rose`, `hearth`, `surface`, ...) makes `load_config` fail. That alone is intended (§6 has no aliases), but two defects turned it into "nothing starts": `bin/pokadot start` used a bare `for ... enable --now` loop under `set -e`, so the failing server unit aborted the script before `pokadot-tray.service` was ever enabled (no icon and no deck), and `_reject_unknown_keys` raised on the *first* unknown key, so the user fixed one key per restart. Now every unknown key in a table is reported in one message, `pokadot_start_units` starts each unit independently and the script exits non-zero with the failing names, `start` validates the config before touching any unit, and a port conflict logs one line instead of a traceback. No migration code was added by design: a stale config is repaired by copying the shipped `examples/config.toml` over `config.toml` (secrets live in `secrets.toml`) and running `pokadot update-frontend` for the new frontend files.

**Next level:** config-on-the-page and desktop comfort. A machine-owned `preferences.toml` layers over `config.toml` (theme only; `config.toml` is never rewritten), reachable from the phone via `GET`/`POST /api/preferences` and from a `preference` button action, and watched by the config poller so a change restyles the deck within a second. Generated pages are appended to the layout. `pokadot desktop` writes KDE launcher entries (now two: toggle and uninstall), baked with absolute repo paths. **Display scaling was designed and then dropped at the user's request**; no `[display]` key exists. Desktop data paths resolve at call time and honor absolute `XDG_DATA_HOME`; importing the module no longer locks installation to a previous user's directory. Browser storage denial no longer prevents initial rendering or page navigation.

**UX pass:** the generated pages were rebuilt after a phone review. The Settings page groups its navigation, uses two columns in portrait and six in landscape (a fixed 4×3 grid made 199×117 keys with 10 px text sideways), drops every emoji, scales the monospace control label with the key width, lights the active theme, and adds a Back key so Settings is no longer a dead end. The settings grid is two columns in portrait and six in landscape. A user `preference` key is a control too: it shows the live value (`theme: ep133 ›`), drops its configured icon, and lights when it reports the active theme. The landscape home page had a separate root-cause bug: the server serialized portrait-computed `pos` values, so on a 6×2 page the last two keys landed in an implicit 28 px third row. Auto-computed positions are no longer serialized and CSS grid auto-flows in the active orientation; explicit `pos`/`span` still is, and is validated against both grids.

**Theme picker split:** the home screen no longer carries a theme key, and the Settings grid no longer lists every theme. `settings` holds Back, Themes (plus the ADB key); the generated `settings-themes` page is the picker, one key per installed theme plus Back to Settings. The cycle (`Next theme`) and `Reset theme` keys were removed entirely at the user's request; a `preference` action with `to = "next"`/`"prev"`/`"reset"` is still legal in a user config, just not shipped. `settings-themes` is in `GENERATED_PAGE_IDS`, so a user page may not take that id and a `nav` may target it.

**Lean-up:** the Settings **Tray** and **Services** switches were removed at the user's request, and with them the code that only existed to serve them: `services.py`, `ServicesAction`, `POST /api/services`, the SSE `services` event, and the `services` row of `/api/health` and the Health read-out. `tray.enabled` is no longer a preference either — `preferences.toml` now holds only `[theme] name`, `GET /api/preferences` returns only `theme` and `theme_override`, and the `preference` action accepts only `theme.name` (`to` = a theme name or `next`/`prev`/`reset`; `toggle` is no longer a valid verb). `[tray] enabled` stays a `config.toml` key and the tray menu's own Enabled checkbox is untouched. Settings is now Back, Themes; the ADB key appears when the justfile defines it. An existing `preferences.toml` with a `[tray]` table is now a load error by design (no migration code): delete the table.

**Theme palette shuffle:** the example themes `sodapop`, `celestia`, `neonsoap` and `midnight` keep their palettes but trade colour roles. Chassis values are unchanged. Roles were chosen for contrast: read-out text stays at least 10.5:1 on the read-out glass, live rails at least 4.2:1 on their chassis, and keycap lettering at least 8.9:1.

**Keypress state colours and a quieter shelf:** the earlier theming pass wired `on`/`error` as theme keys, but every shipped theme's keypress colours were still in the default amber/orange family (eight of eleven had an orange `on`; `ep133`'s `keycap_pressed` was the same `#ffaa00` as its read-out), so a press looked the same in every theme. All eleven themes now carry palette-derived, mutually distinct `keycap_pressed` and `on`: `keycap_pressed` is the cap mixed toward that theme's own signal and must keep the cap's existing ink legible, because the label colour does not change on press (≥ 4.5:1 against the ink, ≥ 1.6:1 against the cap so the press is visible); `on` is picked against the cap it paints on (≥ 4.5:1) — deep for pale-key themes, bright for dark-key ones. `theme.css` no longer carries an unthemed `--accent`: the armed ring and the `:focus-visible` outline use `--accent-focus`, the documented "armed ring" colour, so the hold/double-confirm press state is themed too. At the user's request the six loudest themes were re-paletted quieter, each keeping its identity: `ep133` (clay, muted teal and soft ochre on the light grey panel), `sodapop` (dusty blue, cream keys, muted raspberry), `porcelain` (chalk, jade and graphite; the amber and rust are gone), `oil6` (slate-violet with lilac and periwinkle), `neonsoap` (dusk navy with rose and sage pastels), `velvet` (plum in low light, dusty mauve and muted orchid). `celestia`, `graphite`, `midnight`, `studio` and `twilight` keep their palettes; only their keypress colours changed. Existing config dirs keep their old theme files (`init` never overwrites), so adopting the new palettes means copying `examples/themes/*.toml` over `~/.config/pokadot/themes/` or deleting those files and re-running `init`.

**Repo cleanup:** `examples/themes/` is the only shipped theme source (eleven themes: `celestia`, `ep133`, `graphite`, `midnight`, `neonsoap`, `oil6`, `porcelain`, `sodapop`, `studio`, `twilight`, `velvet`). The old top-level `themes/` duplicate, the captured `docs/gsr-ui-cli.log`, the stale `docs/README.md.orig` backup and the unused `frontend/icons/icon.svg` were removed at the time; `icon.svg` later returned as the canonical icon (Render-load pass below). Empty scratch directories and Python caches were cleared from the checkout. Do not add a second theme shelf: `init` copies `examples/themes/` into the user's config dir.

**Nav press feedback:** a `nav` key used to give no visible feedback: the page render destroyed the key before `.pressed` could be seen. `navPress` now adds `.press-flash` on `pointerdown` and delays `navigate()` by `NAV_FLASH_MS` (180 ms), while `theme.css` animates the cap toward `--keycap-pressed` and back over `--press-flash-duration` (same 180 ms).

**PC config editor:** the user requested config editing from Settings, then chose opening the PC editor over a raw web editor and chose KDE's default application over the tray's editor fallback chain. Settings therefore gains an always-present Edit Config key backed by a fixed, shell-quoted `xdg-open` detach action. This extends the generated-page action mix in §5 and the PC-only command location rule in §4, but does not relax the prohibition on serializing commands, paths, URLs or secrets. No raw config API, Android text editor, dependency, frontend file or build step was added.

**Edit Files submenu:** the user then requested the file-launcher suggestion, explicitly limiting it to `config.toml` and `justfile`. The direct Edit Config key became Edit Files → `settings-files`, with Back and two fixed detached opener actions. No theme-editor key was added because the user considers the webapp theme picker the better UX; no Secrets key was added. The new page is in `GENERATED_PAGE_IDS`, so user pages cannot reuse its ID and nav targets validate normally. No frontend file, dependency, raw file API or build step was added.

**Sysadmin ergonomics:** the standalone `bin/pokadot-uninstall` script is gone. `uninstall` is now a bash subcommand of `bin/pokadot` next to `start` and `stop`, with its body moved to `pokadot_uninstall()` in `scripts/lib.sh`; the desktop launcher runs `bin/pokadot uninstall`. The wrapper also strips a leading `--config-dir PATH`/`--config-dir=PATH` and re-injects it, so the bash subcommands accept the flag before or after the subcommand like the Python CLI, and a bare `pokadot --help` lists start/stop/toggle/uninstall before the Python help. Suggested but not built: a `pokadot restart`, and `start`/`stop` also accepting `--now`-style unit selection. (`pokadot logs` and `pokadot open` were suggested here and built in the studio refresh round.)

**Just-default runner:** command buttons now default to `just`. `just` (Arch `extra`) is a required dependency; `init` copies `examples/justfile` to `<config_dir>/justfile`; a bare `action = { recipe = "..." }` (or `type = "just"`) runs that recipe via `just --quiet --justfile ... --working-directory ...` with the same process-group semantics as `shell`; `check = "just", recipe = "..."` is a new state check; `tracked` now accepts a `just` detach action. Recipes are validated at config load (`just --summary`); missing justfile/recipe/parse error is a load error, a missing binary degrades to a warning. Presses of missing binary report `unavailable`. All shipped example commands were converted to recipes in `examples/justfile` (mic, gsr, dictation×2, notify, temp-file, sounds, starter true/false/sleep), and those recipes now delegate to bash scripts in `examples/scripts/` (copied to `<config_dir>/scripts/` by `init`); the pre-refactor configs were snapshotted verbatim into `backups/<name>-<timestamp>` in the repo at the designated user's request. `ShellActionRunner` was renamed `ActionRunner` (`actions.py`), attribute `app.shell` → `app.runner`. The justfile itself is never watched: `just` re-reads it per press, so edits apply without reload. Verified with the real `just` 1.59.0: recipe press ok/failed, recipe state checks, detach+tracked, config validation errors, CLI validate of the converted examples.

**Studio refresh:** user approved a new visual identity, an opt-in portable starter while preserving the personal default, and a balanced reliability/CLI pass. This explicitly relaxes §8's EP-133-only styling: the headerless grid, rails, touch guards, layer stack and theme schema remain, but caps are flat with softer corners and mixed-case lettering. `examples/themes/studio.toml` adds an optional ink/citrus/sea-glass palette; no existing palette or selection changes. `examples/config.toml` is unchanged. `init --preset portable` seeds `examples/starter.toml` only when config.toml is absent; default `personal` preserves previous behavior. New secrets files receive mode 0600; existing ones are never chmodded. Theme references used by init must match the safe bare-name pattern before constructing paths. Backup names get numeric suffixes on timestamp collisions. `themes` marks the theme `[theme] name` selects. `doctor --config-dir` forwards the selected directory. `open` launches the browser and the Deck desktop entry now uses it; `logs [-f] [-n COUNT]` reads all three user units without a shell. These add no dependencies. Explicit config directories still do not rewrite the installed service units' config selection; use foreground `run` for isolated previews.

**Render-load pass:** a Firefox software-WebRender profile showed the Renderer thread at 98.6% of a core while idle (~124 ms per composite, gradient raster 37%). With user approval: the keycap gradient/gloss/underglow flattened to a solid cap with zero-blur shadows, the infinite `armed-pulse` `filter` animation was removed entirely, and chrome animations were limited to `opacity`/`transform` (the rail overlays were later retired entirely — §8). Icons: the user supplied `frontend/icons/icon.svg` (black strokes on transparent; the delivered file's `1em`/`currentColor` were normalized to `24`/black with approval) and it replaced the removed `man-icon.png` as canonical; `render-icons.sh` rasterizes it via ImageMagick density (viewBox 24) and forces RGBA output because an all-monochrome PNG came out grayscale, which the tray decoder rejects; manifest/favicon references point at `icon.svg` plus the regenerated PNGs.

**Generative keycap tones (retired):** the schema once swapped `keycap_highlight` for two generative inputs, `keycap_rise` and `keycap_fall`, which app.js mixed per key into a cap ramp. The studio refresh flattened the caps, and the tone logic and both keys were removed in the maintainability pass; old theme files setting `keycap_highlight`, `keycap_rise` or `keycap_fall` must delete those lines (they are unknown-key errors).

**Single config file:** `preferences.toml` was removed at the user's request — a second file that layered over `config.toml` and won over it was a complication with no payoff. `preferences.py` and `preference_set.py` are gone; `theme_change.py` resolves a theme pick into a concrete name and `config.write_theme_name` edits only the `[theme]` `name` line of `config.toml` (comment-preserving, atomic, validated by re-parsing before it replaces the file), so every setting lives in `config.toml`. `GET /api/preferences` returns just `theme` (no `theme_override`), and `reset` deletes the `name` line (and the `[theme]` header when nothing else is left in the table). The config poller watches `config.toml`, `secrets.toml` and the active theme file only.

**Keypress sound:** the deck can now play a clip on the phone itself when a key is pressed; the PC stays silent. `[keypress-sound]` (`enabled`, `file`, `volume`; absent = off) is parsed by `config._parse_keypress_sound` into `model.KeypressSound`, serialized into the layout payload as `keypress_sound` (`{enabled}` or `{enabled, url, volume}`) and included in `layout_version`, so a config edit hot-reloads the deck like any other layout change. `keypress_sound.py` serves the bare file name from `<config_dir>/sounds/` at `GET /api/sound/<name>` (traversal-safe, `no-cache`, audio MIME by suffix); `init` copies the repo's `sounds/` into the config dir like `flavor/`. The frontend preloads a pool of three `Audio` elements in `applyKeypressSound()` (called from `loadLayout`) and `playKeypressSound()` fires at the top of `press()` and `navPress()` — synchronously inside the pointer/click handler, because the autoplay policy only permits playback during a user gesture. A blocked or failed play is swallowed; it never affects the press. The clip is never a command, a path or a secret: only a file name the server validates and serves.

**Keypress haptics:** the frontend's `navigator.vibrate()` calls were dead on the user's browser. Firefox for Android cannot vibrate a page: Gecko gates `vibrate()` on `dom.vibrator.enabled`, which `StaticPrefList.yaml` defaults to `false` with no Android override, so the binding is absent since FF 129 (bug 1900037); and FF 79–128 exposed the API but resolved the `vibration` permission to `UNKNOWN` and posted a `Vibration:Request` nobody answers, so it returned `true` and never buzzed (bug 1653318, still open; the W3C Vibration implementation report lists Gecko as *Removed* and its manual Android tests as all FAIL). Blink is the only engine with a functional implementation. The phone is already attached over adb for the tunnel, and Android 12+ exposes `cmd vibrator_manager`, so `haptics.py` fires `adb [-s serial] shell cmd vibrator_manager synced [-f] oneshot <ms>` fire-and-forget from `App.buzz()` at the top of `api_press` (before the action runs, so the motor starts on the press itself). `-f` is AOSP's `ATTRIBUTES_ALL_BYPASS_FLAGS` (silent, DND, haptic sliders). Two command details are load-bearing and were both wrong on the first pass: the service is `vibrator_manager` — `SystemServer` publishes nothing named `vibrator` since Android 12, so `cmd vibrator` fails with `Can't find service` — and the `-B` background flag exists only from Android 13, where on 12 an unknown flag ends the option loop and leaves `nextEffect()` with an empty composition, so the press looks successful and stays silent. The command therefore waits out the vibration; the process is spawned detached and reaped in the background, so that costs the press nothing. `[haptics]` (`enabled`, `duration_ms`, `serial`, `bypass_settings`; absent = off) is parsed by `config._parse_haptics` into `model.Haptics` and reaches the client as `haptics: {enabled}` only. The buzz is gated on `haptics.enabled` **and** `keypress_sound.enabled` (`haptics.haptics_enabled`, mirrored by the frontend's `hapticsEnabled()`), so one switch silences the whole keypress cue; the client's `navigator.vibrate` calls are gated the same way. `adb` failures (no device, a pre-12 phone, missing binary) never affect the press and are logged at warning only when the failure state flips, so a disconnected phone does not fill the journal. `nav` keys never POST, so they get no server buzz. The verified-on-hardware gap stays: the VM has no phone, so the actual motor response is the user's to confirm.

**Keypress haptics, hardware pass:** the user confirmed on the Android 14 phone that 25 and 50 ms are too short to feel and 100 ms and up buzz, so `DEFAULT_HAPTICS_DURATION_MS` moved from 25 to 100 (`examples/config.toml`, `docs/config-examples.toml` and the schema/field reference here follow). Two §6 gaps were closed in the same round: `haptics.vibrate()` now resolves one serial when `serial` is empty and the direct adb call fails with `more than one device/emulator` (Wi-Fi `:` transport first, else USB, matching `scripts/tunnel.sh`) and retries once, and a `pokadot haptics [--duration MS]` subcommand loads the config, prints the gate, `duration_ms`, `serial`, `bypass_settings`, the exact argv and the adb result, and fires one buzz for calibration. The gate and the `{enabled}` payload are unchanged. Verified: `compileall` and `node --check` clean; `pokadot haptics` against the attached phone (100 ms and 250 ms felt by the user, 25 and 50 ms not); fresh `init` writes `duration_ms = 100`; validation probes unchanged.

**Tray Open config:** the tray's `Open config` item did nothing on a real desktop. The old `tray_systemd.open_file` tried `$VISUAL`, then `$EDITOR`, then `kate`/`kwrite`/`gedit`/`xdg-open`, and reported success as soon as `Popen` returned — so a terminal editor (`EDITOR=nano` in the session environment) started, printed "Standard output is not a terminal" and exited 1, the fallback chain was never reached, and nothing appeared. The chain is gone: the tray runs `xdg-open` on the URL or path, exactly like the deck's Edit Files keys (§8). The C++ rewrite preserves this behavior.

**Config backup/restore:** `backup-config`/`restore-config` (new `backup.py`) snapshot and restore the whole config dir as a .tar.gz with a `pokadot-backup.toml` manifest at the root carrying sha256 + size for every file; restore verifies the manifest and every member before writing and prompts `[y/N]` before overwriting an existing config dir (secrets.toml included, archive and restored file both 0600). Verified against a throwaway config dir: round trip is byte-identical, `frontend.bak-*` is skipped, and tampered content, same-size edits, unlisted files, a missing manifest, a missing file, a `../` manifest entry, a plain tar and a non-gzip file are all rejected before anything is written.

**Themable state colours:** `on` (active key border + 14% fill wash) and `error` (failed press flash) moved from hardcoded `--on`/`--error` in `theme.css` into the theme schema (`THEME_COLOR_FIELDS`, `THEME_PROPERTIES`, `Theme`), so a palette chooses them. All eleven shipped themes set both, picked against their own keycap/chassis and at about 4.5:1 for `error` against the light flash lettering. This reverses the earlier "keep state signals out of the config contract" rule: they stay semantic, but the hues are decoration. `theme.css` keeps `#e0512e`/`#d64545` as the fallback, which is what `ep133` sets explicitly, so the default look is unchanged. Existing installs need `pokadot update-frontend` for the `THEME_PROPERTIES` mapping and the fresh theme files from `examples/themes/`.

**Keypress sound folders:** `[keypress-sound] file` became `folder`, and `[flavor]` gained a matching `folder`, so the user's `sounds/keypress/` pile of clips is what a press draws from. Both values are folder paths relative to the config dir (defaults `sounds/keypress` and `flavor`), validated by `config._expect_folder`: absolute paths, `..` parts and a leading `~` are load errors, so a folder can never leave the config dir. `model.KeypressSound` now carries `folder` plus the sorted `files` scanned at load time (`keypress_sound.sound_files`), and its payload is `{"enabled", "urls", "volume"}` — a list, so the client picks one at random per press. An enabled section whose folder is missing or holds no supported clip is a load error naming `keypress-sound.folder`; a disabled one is never scanned. `make_sound_routes` and `make_flavor_routes` now take a `Callable[[], Path]` instead of a fixed path, so a config edit that changes either folder takes effect on the next request without a restart; `config.flavor_dir` is gone (`flavor_folder` lives on `model.Config`, server-side only). `ConfigStore.mtimes()` also watches the keypress folder, so dropping a clip in reloads the layout with the new list. Frontend: `applyKeypressSound()` preloads one `Audio` per URL, `playKeypressSound()` picks one with `Math.random()` and clones the element when that clip is still sounding, so fast taps still overlap; `KEYPRESS_SOUND_POOL_SIZE` and `state.keypressSoundIndex` are gone. Verified: `compileall` and `node --check` clean; `pokadot validate` on the example config; a foreground run on a throwaway config dir serving 14 clips in `sounds/keypress/`, 200 + `audio/ogg` on `/api/sound/keypress-1.ogg`, 404 on a traversal attempt, a custom `[flavor] folder = "pets"` serving a sprite, and a clip added to the folder appearing in `/api/layout` after the reload (15 URLs, `config reloaded` logged); the load errors for an old `file` key, a missing folder, `../` and an absolute path were each checked.

**Deployment prep (packaging + generic examples):** the project is prepared for distribution to other users. One example config: `examples/config.toml` is the only shipped config (the personal deck, `examples/starter.toml`, `docs/config-examples.toml` and the `init --preset personal|portable` machinery are gone). Its active buttons work on a fresh install and touch nothing — `hello` (`notice = true` output dialog), `notify` (notify-send), `run-5s` (detach + tracked), `fail-demo` (red flash), `touch-file` (just state check), `http-demo` (GET the public `/`; `/api/*` needs the pairing cookie), `go-sounds` → a soundboard page with `play-slam`, and Settings — and a commented **Boilerplate** block carries the rest: inline bash, `pos`/`span`, `confirm`, process/command checks, `ydotool` hotkeys, webhooks, OBS actions and `obs` state, `preference` keys, `min_interval`/`on_repeat`, the KDE `mic` button. Machine-specific example scripts were dropped (`dictate-*`, `gsr-*`, `system-update`, `play-airhorn` and the recipes that wrapped them); `hello.sh` was added, `play-slam.sh` now plays the shipped `sounds/slam.ogg` relative to the config dir, and the shipped example selects the `studio` theme with `[tunnel] autolaunch = true` (flipped from false at the user's request so a fresh install opens the deck on the phone when plugged in), `[tray] enabled = true`, 15%/40% flavor and 0.6 keypress volume. Arch packaging lives in `packaging/` (§9 "Packaging"): `PKGBUILD` + `pokadot.install`, installs to `/usr/lib/pokadot`, ships the units/launchers in pacman-owned directories, and the install script prints the ADB and phone USB-debugging instructions. `pokadot init` now reports ADB presence, whether a phone is connected/authorized and the USB-debugging steps (`_report_adb` in `cli.py`); `doctor.sh` gained the same hint when no device is attached. `packaging/release.sh` (see §9 Packaging) makes the release repeatable: it packs the checkout into the PKGBUILD's source tarball, syncs `pkgver`/`pkgrel` from `__version__`, refreshes `sha256sums`/`.SRCINFO` and emits `pokadot-<pkgver>-<pkgrel>.src.tar.gz`, which was verified to build in an empty directory with `makepkg` alone. Verified: `makepkg` builds `pokadot-0.1.0-1-any.pkg.tar.zst`; extracted package's `init` + `validate` + foreground `run` on a throwaway config dir (ports remapped) press `hello`/`run-5s`/`fail-demo`/`touch-file`/`http-demo` ok, `tracked` and `just` states follow, and the `.install` functions print as intended. Not verified: an actual `pacman -U`/`-R` cycle (no root in the VM), the packaged unit/launcher skip paths (they key off `/usr/lib/systemd/user` and `/usr/share/applications`, which only exist after a real install), and the `notify` button (needs a session bus notification daemon).

**Instant keypress sound:** the keypress cue was already triggered synchronously on `pointerdown` (before the POST), but playback went through a pool of preloaded `HTMLAudioElement`s whose `play()` could still wait on the element's buffer or media-pipeline startup — the 28 preloads (14 clips × 2 voices) queue through the browser's per-origin connection limit over the adb tunnel — so the click landed tens to hundreds of ms after the tap and read as "after the press registered". Clips are now fetched once at layout load and decoded into in-memory `AudioBuffer`s, played as one-shot `BufferSource` nodes: playback starts from decoded samples with no per-press network or element cost. The `Audio`-element pool, its voice cycling and the `visibilitychange` healing (`setupKeypressSoundRecovery`) are removed — decoded buffers cannot be lost to sleep. The shared `AudioContext` is created lazily and resumed on the first gesture and on any press while not running. Verified: `node --check` clean. Not verified on the real phone: the VM has no audio output (§2).

**Memory footprint triage and C++ tray:** the user reported ~100 MB while idle. Measurement showed the server at ~45 MB RSS / ~40 MB PSS and the Python tray at ~50 MB RSS, together ~95 MB. Two root causes: (1) `config.py` imported `keypress_sound`, which imported `aiohttp.web` via `static.py` at module level, so the tray and every CLI command loaded the whole HTTP stack (~15 MB RSS) they never use — `make_sound_routes()` now imports `aiohttp` and `static` locally, dropping the tray to ~35 MB and making CLI commands much lighter; (2) the tray's `python-dbus` + `python-gobject`/GI stack cost another ~20 MB. With the user's approval the tray was rewritten as a small C++ binary (`src/tray/pokadot_tray.cpp`, §7) linked directly to `libdbus-1`, with a minimal two-key TOML scanner and pre-generated ARGB32 icon bytes. It is ~4.8 MB RSS at idle, so server + tray is now ~50 MB (about half the original). Parity was preserved for SNI registration/retry, `Status`, pixmaps, the six-item dbusmenu, 1 s config hot-reload, 2 s unit polling, forked `systemctl` toggle, `xdg-open` deck/config, clean exit on SIGINT/SIGTERM and `Exit`. `python-dbus`/`python-gobject` are no longer optional dependencies. The package became `arch=(x86_64)` with a `build()` step (§9); `bin/pokadot-tray` compiles on demand in a checkout, while the packaged unit execs the prebuilt binary. Verified in the VM: `gdbus`/`dbus-send` readback of all SNI properties (including both pixmaps, correct ARGB32 bytes) and the complete dbusmenu tree, `RegisteredStatusNotifierItems` on the live Plasma watcher, `Status` flipping Active/Passive on a config edit with last-good retention on a bad edit, stable ~4.8 MB RSS, `makepkg` producing a working x86_64 package with the binary and rendered unit. Not verified: icon appearance and real menu clicks in Plasma, and the toggle's actual `systemctl` effect (no services enabled in the VM).

**Pairing token (single-user auth):** §1 and §4 changed with the user's approval: one random token in `<config_dir>/token` (0600) guards `/api/*` through a year-long `HttpOnly`/`SameSite=Strict` cookie set by `GET /api/login?token=…`; static files stay public. `security.py` checks the cookie after Host/Origin and applies the response headers to `HTTPException`s too, so 401/403/415 keep `nosniff`, `no-referrer`, `X-Frame-Options` and no CORS. `cli.py` gained `pair` (adb stdin launch, Firefox then Chrome by explicit package), sends the cookie from `status` and prints the login URL from `url`; `init` now tells the user to pair. `backup.py` leaves `token` out of new archives and restores an old one as 0600. `examples/config.toml`'s HTTP demo now fetches the public `/` instead of `/api/status`, and no token is put in config. Existing installs need `pokadot update-frontend` for the 401 message. The frontend shows a sticky "Not paired: run `pokadot pair`" overlay on 401, retries on visibility change when pairing succeeds elsewhere, and no longer stacks a visibility listener per SSE reconnect. Verified in the VM: 401 without a cookie and with a wrong cookie/token, 303 + `Set-Cookie` on correct login, 200 on `/api/layout` and `/` with a cookie, press and SSE with a cookie, token mode 0600, empty token refusing to start, `pokadot status` with a cookie, and a backup archive without `token`. A failed `pair` prints adb's message with the token redacted (so the real cause is visible without leaking it). A docs pass kept README's terse Quickstart line, gave GUIDE a dedicated first-run pairing section, and rewrote the comments after the first ~100 lines of `examples/config.toml` in the user's terse house style; those opening lines are the user's own and stay untouched. Not verified: a real phone, Firefox/Chrome and adb (§2).

**One sound script for every clip:** the example soundboard no longer needs a recipe and script per clip. `JustAction` gained `args` (a tuple of strings from the action's `args` list), `actions.command_args` appends them to the `just` argv with no shell, and `config._expect_string_tuple` rejects non-lists, non-strings and NUL bytes; they are config data and never reach `/api/layout` (verified). One `play-sound file:` recipe delegates to `scripts/play-sound.sh {{quote(file)}}`; the script enforces a relative path inside the config dir, a supported audio extension and a readable file, then `exec`s `pw-play` with a `paplay` fallback, so `on_repeat = "restart"` kills the player itself. `play-slam.sh` and its recipe are gone; the example Slam key passes `args = ["sounds/slam.ogg"]` and a second Beep key reuses the same recipe. Verified in the VM: `compileall`, `just --summary`, `pokadot validate` on a staged config dir, the `command_args` argv, and stub-player presses through both `pw-play` and `paplay` (spaces/quotes preserved, bad paths/extensions and a missing arg refused, no player → exit 1). Not verified: real audio output (§2).

The rounds above are a historical log of how the project got here; they reference the former unittest suite, which was later removed (§11). Where a round contradicts a section above, the section above wins.

**Not verified on real hardware:** audio output, keystroke injection, a real OBS instance, the phone, the USB tunnel on a real device, PWA installation, haptics, wake lock, `pokadot pair` against a real Chrome/adb, and the real KDE tray host's visual rendering and menu clicks. Registration and SNI/dbusmenu readback were verified against the live Plasma StatusNotifierWatcher in the VM; actual `systemctl` toggling, Open config and icon appearance were tested only against the fake systemctl/private bus or read over D-Bus.

**Manual check list for the target PC**
1. `./bin/pokadot start` (runs `init` on first run), then `./bin/pokadot validate` and `./bin/pokadot doctor`. For the package path: `cd packaging && makepkg -si`, confirm the install script prints the ADB/USB-debugging steps, then run `pokadot start`/`validate`/`doctor`/`url` as the normal user.
2. Confirm the services are up: `systemctl --user status pokadot.service pokadot-tunnel.service pokadot-tray.service`.
3. Connect the phone by USB, authorize debugging, enable and start `pokadot-tunnel.service`.
4. `./bin/pokadot status`: server up, tunnel mapping present.
5. `./bin/pokadot pair`; confirm Firefox or Chrome opens the deck and it renders; Add to Home screen. `./bin/pokadot url` pasted into a desktop browser must pair that browser too. An unpaired browser shows "Not paired: run `pokadot pair`". Restart the server and reload the phone: still paired. Delete `<config_dir>/token`, restart and confirm both browsers must pair again.
6. Open Settings from the example key, rotate the phone: confirm the grid reflows to two/six columns and carries Back, Edit Files, Themes (plus the Wireless/USB switch, which lights while the phone is on Wi-Fi and shows the recipe's output in a notice dialog), Back returns to the deck. Tap Edit Files: its submenu carries Back, config.toml and justfile, with no theme or Secrets key. Either file key opens that file in KDE's default PC application; a valid config save hot-reloads, an invalid one leaves the deck running, and justfile edits apply on the next press. Back returns to Settings. Open Themes: the active theme is lit, tapping one restyles the deck, and Back returns to Settings.
7. Press a sound button and confirm audio. Then tap keys: each press plays one of the clips in `sounds/keypress/` at random, and a clip dropped into that folder joins the rotation without a restart. With `[haptics]` enabled, confirm the same press buzzes the phone: `./bin/pokadot haptics` first (Android 12+ only; `adb shell cmd -l | grep vibr` names the service if it is missing), then a deck press. Disable `[keypress-sound]` or `[haptics]` and confirm the buzz stops, and that a phone in silent/DND still buzzes while `bypass_settings = true`.
8. For OBS, uncomment the `obs` buttons in the Boilerplate block of `config.toml` (and the `[integrations.obs]` section), set `secrets.toml`, press Record and confirm the label flips to "STOP REC"; switch scenes and confirm the key states follow.
9. With hotkey buttons: `systemctl --user enable --now ydotool.service`, re-login for `input`, confirm a hotkey works.
10. Set `[tray] enabled = true`, save, and confirm the KDE tray icon appears within a second without restarting anything (no optional Python packages needed).
11. Right-click the tray icon: toggle Enabled off and on; confirm `pokadot.service` and `pokadot-tunnel.service` stop/start and the checkbox follows. Open config opens `config.toml`; Exit removes the icon and leaves the services running.
12. Start `pokadot-tray.service` again (or run `./bin/pokadot start`); confirm the icon returns.
13. Unplug and replug the phone; confirm the tunnel re-applies and the deck reconnects on its own.
14. Packaged install: `pokadot uninstall --purge` then `sudo pacman -R pokadot`; confirm no pokadot unit, launcher, icon or config is left behind.

---

## 13. Open items for the user (do not guess; ask)

- Final project/package name (`pokadot` is a working name).
- Which real buttons they want in their initial config (the example config should stay generic).
- `backups/` in the checkout still holds the pre-cleanup personal config snapshots; they are not
  packaged, but they should be deleted before the repo is published.
- `pkgver` is `0.1.0` and the `PKGBUILD` `url`/`license` fields are placeholders; set them before
  publishing the package.
