# pokadot — agent guide

## Scope and sources of truth

Pokadot is a self-hosted, Stream Deck-style button panel. A Python/aiohttp server on a Linux PC runs actions and tracks state; an Android browser/PWA is a thin touchscreen client connected through `adb reverse`. An optional, separate C++ process provides a KDE system tray icon.

This file describes **the tracked codebase and a fresh `pokadot init` installation**. It does not describe any existing machine's configuration.

- Each installation's `~/.config/pokadot/` is user-specific. Never treat its buttons, recipes, themes, paths, tokens, secrets, or enabled features as project defaults, and never copy its contents into project documentation.
- Use `examples/` for shipped configuration and recipes, and use the source code for actual behavior. `docs/GUIDE.md` is the user-facing guide; `docs/BUTTONBUILDER.md` is a standalone prompt, not an implemented CLI.
- Keep this file current when behavior or shipped defaults change. Remove obsolete material rather than appending changelogs, personal setup notes, or historical verification logs.
- Test with a throwaway `--config-dir`. When testing `init`, also isolate `HOME` so unit files and launchers do not touch a real installation.

## Architecture and constraints

```text
Android browser/PWA
  -> http://localhost:<port>
  -> adb reverse
  -> 127.0.0.1:<port> on the PC
       Python/aiohttp server
       ├── config validation and hot-reload
       ├── just / shell / HTTP / OBS / preference actions
       ├── polling, tracked-process and OBS state
       └── JSON API, SSE and static frontend

KDE tray <- session D-Bus -> separate C++ pokadot-tray-bin
                                   ├── StatusNotifierItem + dbusmenu
                                   └── systemctl --user + xdg-open
```

- Runtime is Python 3.11+ with `aiohttp`; configuration uses stdlib `tomllib`. There are no pip packages, virtual environments, Docker images, npm dependencies, frontend bundlers, or frontend build steps.
- `just` is the default command runner. Inline `type = "shell"` bash remains available for one-offs. The phone needs `adb` on the PC and authorized USB debugging.
- The frontend is plain HTML/CSS/JS served from the installation's config directory.
- The optional tray is C++17 linked directly to `dbus-1`; it does not embed Python or use GLib. A checkout build needs `g++` and `pkg-config`.
- Normal server operation does not require root. Installation and package-management commands may explicitly use `sudo`.

## Repository map

```text
src/pokadot/
  __main__.py          server entry point; fixed 127.0.0.1 bind
  server.py            app, routes, config store, preferences and SSE
  config.py            TOML loading, validation, secrets and config rewrites
  model.py             typed config and secret-safe layout serialization
  actions.py           just/shell process execution
  state.py             polling, deduplication, tracked processes and rechecks
  security.py          Host/Origin/auth/content-type middleware
  auth.py              pairing token and cookie
  settings_page.py     generated Settings, Edit Files and Themes pages
  theme_change.py      theme preference resolution
  static.py            traversal-safe frontend/asset/media serving
  flavor.py            optional sprite routes
  keypress_sound.py    optional keypress clip scanning and routes
  haptics.py           optional adb vibration
  frontend_sync.py     shipped-frontend comparison
  cli.py               Python CLI and init/update/backup operations
  backup.py            verified config archives
  desktop.py           KDE/XDG launchers
  integrations/        integration protocol/base and obs-websocket v5 client
src/tray/              C++ tray and generated icon bytes
frontend/              shipped static frontend and canonical icons
examples/              fresh config, justfile, scripts, secrets example and themes
examples/desktop/      optional desktop-control example set (not copied by init)
flavor/                sprite files copied by init
sounds/                sound-button and keypress clips copied by init
scripts/               tunnel, doctor, tray build and icon render helpers
systemd/               server, tunnel and tray user-unit templates
bin/                   checkout wrappers for the CLI and tray
packaging/             Arch PKGBUILD, install hooks and release tooling
docs/                  user guide, security model and button-builder prompt
```

## Fresh installation and shipped defaults

### Config location and initialization

The config directory is selected in this order:

1. `--config-dir PATH`;
2. `POKADOT_CONFIG_DIR`;
3. legacy `pokadot_CONFIG_DIR`;
4. `~/.config/pokadot/`.

`pokadot init` creates missing files without overwriting existing ones:

| Source | Destination |
|---|---|
| `examples/config.toml` | `<config_dir>/config.toml` |
| `examples/secrets.toml.example` | `<config_dir>/secrets.toml` (mode 0600 when created) |
| `examples/justfile` | `<config_dir>/justfile` |
| `examples/scripts/` | `<config_dir>/scripts/` |
| `examples/themes/` | `<config_dir>/themes/` |
| `frontend/` | `<config_dir>/frontend/` |
| `flavor/` | `<config_dir>/flavor/` |
| `sounds/` | `<config_dir>/sounds/` |

It also creates `assets/icons/`, renders the three user units into `$HOME/.config/systemd/user/` unless packaged units already exist, installs the two KDE/XDG launchers and icon where applicable, and reports ADB/phone setup. The server creates `<config_dir>/token` with mode 0600 on first start.

`init --reset-frontend` is the explicit destructive exception: it replaces the config-dir frontend with shipped files. When `pokadot update-frontend` changes covered files, it backs up the existing frontend first.

### What a bare init actually installs

The shipped `examples/config.toml` currently selects:

```toml
[server]
port = 8765

[tunnel]
autolaunch = true

[tray]
enabled = true

[theme]
name = "studio"

[flavor]
enabled = true
folder = "flavor"
cycle_seconds = 0
portrait = { height_percent = 15, align = "right" }
landscape = { height_percent = 40, align = "right" }
opacity = 80

[keypress-sound]
enabled = true
folder = "sounds/keypress"
volume = 0.6

[haptics]
enabled = true
duration_ms = 100
serial = ""
bypass_settings = true
```

These are **example-file values**, not settings read from an existing installation. The fresh example has two user pages and eleven user buttons: a `home` grid (4×3 portrait, 6×2 landscape) with harmless demos/navigation, and a 3×3 `sounds` page. Generated Settings pages are additional and are not included in that count.

The fresh tree currently contains 24 TOML themes, twelve example recipe scripts, fourteen keypress clips, one flavor GIF, and `sounds/slam.ogg`. The shipped recipes are exactly those in `examples/justfile`: demos, `play-sound`, phone ADB transport helpers, and microphone mute helpers. Other recipes exist only if a user adds them.

`examples/desktop/` is a separate, opt-in example set (GSR screen recording, region and pause/resume, microphone mute, EasyEffects show/hide) with its own `config.toml`, `justfile`, `scripts/` and `README.md`. It needs extra packages and desktop services, so `init` does not copy it; users copy or merge it into a config dir manually. Keep its sanitized scripts generic (no personal paths) and document prerequisites in its README and `docs/GUIDE.md`.

### Parser defaults when sections are omitted

Do not confuse the shipped example above with defaults applied by `config.py`/`model.py`:

- Port defaults to 8765; `[tunnel] autolaunch` defaults to **false** when omitted, although the shipped example sets it true.
- `[tray] enabled` defaults to true. OBS is disabled when `[integrations.obs]` is absent.
- No theme is selected when `[theme]` is absent; frontend stylesheet defaults apply.
- Flavor defaults to enabled, folder `flavor`, no cycling, portrait 15%/right, landscape 85%/right (landscape alignment falls back to portrait), and opacity 0 (stylesheet default). A missing/empty sprite folder simply produces no pet.
- Keypress sound and haptics are disabled when their tables are absent. If a table exists, `enabled` defaults to true. Sound defaults to `sounds/keypress`, volume 0.6; haptics defaults to 100 ms, automatic adb serial, and `bypass_settings = true`.

## Configuration contract

`examples/config.toml` is the annotated reference. At minimum, a config needs one `[[page]]`; page and button IDs must be unique, and buttons are globally addressed by ID.

```toml
[[page]]
id = "home"
columns = 4
rows = 3
landscape = { columns = 6, rows = 2 }

  [[page.button]]
  id = "run-5s"
  label = "Run 5s task"
  icon = "⏳"
  action = { recipe = "live-5s", mode = "detach", on_repeat = "restart" }
  state = { check = "tracked" }

  [page.button.appearance.on]
  label = "Running"
  color = "accent_live"
```

- Pages support `columns`, `rows`, optional `landscape = { columns, rows }`, and buttons. Generated page IDs `settings`, `settings-files`, and `settings-themes` are reserved.
- Buttons support `label`, `icon` (emoji or a path under `assets/`), `color`, optional 1-based `pos = [row, col]`, `span = [rows, cols]`, `confirm = "hold"|"double"`, `notice`, `action`, `state`, and `[page.button.appearance.on|off|unknown]` overrides (`label`, `icon`, `color`, `sublabel`).
- Auto-positioned buttons are validated on the server but their computed positions are not serialized; CSS grid auto-places them in the active orientation. Explicit positions/spans must fit both orientations and cannot overlap.
- A button color is a `#rgb`/`#rrggbb` literal or one of the eleven theme roles: `chassis`, `chassis_shade`, `accent_live`, `accent_focus`, `accent_readout`, `underglow`, `underglow_core`, `keycap`, `keycap_pressed`, `on`, `error`. Role names follow theme changes; literals do not. `underglow*` remains accepted for compatibility but paints nothing in the current frontend.
- `confirm` is only a frontend gesture guard, not authorization. `notice` is valid only for just/shell actions; only wait-mode output can be shown, clipped to 40 lines and 2000 characters per output stream.

### Actions

| Type | Important fields | Behavior |
|---|---|---|
| `just` (default) | `recipe`, optional `args`, `mode`, `timeout`, `on_repeat`, `min_interval` | Runs a named recipe from `<config_dir>/justfile`; arguments are appended as argv, not shell text. |
| `shell` | `run`, plus the common execution fields | Runs inline bash with `bash -c`. |
| `http` | `url`, `method`, `headers`, optional `json` or `body` (not both), `timeout` | Success is a 2xx response. |
| `obs` | `request`, optional `data` | Calls obs-websocket v5; success requires `requestStatus.result == true`. |
| `nav` | `to` | Client-side page navigation to a page ID, `back`, or `home`; the frontend does not POST it. |
| `preference` | `set`, `to` | Server-side theme or boolean preference change that rewrites `config.toml`. |

For just/shell actions, `mode` is `wait` (default) or `detach`; `timeout` defaults to 10 seconds for wait mode. `on_repeat = "ignore"|"restart"|"parallel"` applies to detached processes. `min_interval` applies to both modes. Presses of one button are serialized by a per-button lock.

Preference keys are `theme.name`, `keypress-sound.enabled`, `haptics.enabled`, and `flavor.enabled`. Theme targets are a theme name or `next`/`prev`/`reset`; boolean targets use `toggle` in config actions, while the HTTP preference API also accepts explicit booleans.

### State checks

| Check | Fields | `on` means |
|---|---|---|
| `tracked` | none; requires just/shell + `detach` | That button's detached process group is alive. |
| `process` | exactly one of `name` or `pattern`, optional `interval` | `pgrep -x` or `pgrep -f` exits 0. |
| `command` | `run`, optional `interval`, `timeout` | Inline bash exits 0. |
| `just` | `recipe`, optional `interval`, `timeout` | The recipe exits 0. |
| `obs` | `source` | OBS reports `recording`, `streaming`, `scene:<name>`, or `mute:<input>`. |

The default poll interval is one second and check timeout is two seconds. Buttons without `state` are stateless and have no entry in state snapshots.

### Themes, validation and reload

`[theme] name = "name"` selects `themes/name.toml`. Theme files are flat collections of optional color roles; `name` is tolerated but ignored. Unknown keys and invalid colors are load errors.

Validation rejects unknown keys with full key paths, duplicate IDs, invalid grids/nav targets, incompatible action/check pairs, invalid `notice` usage, missing secrets, and missing referenced just recipes. `${secrets.name}` references resolve from `secrets.toml`. Missing icon files are warnings. Recipe validation uses `just --summary --justfile ...`; a missing `just` binary degrades to a warning.

The server polls config, secrets, the active theme, and the enabled keypress-sound folder about once per second. A valid layout-affecting edit replaces the active config, rebuilds state, and emits an SSE layout event; an invalid edit leaves the last good config running and logs the error. Justfiles are read afresh for recipe validation and presses, but are not themselves watched.

## Security invariants

The server executes commands, so these are load-bearing:

1. Bind only `127.0.0.1`; the bind address is not configurable. Do not expose the plain-HTTP server directly to a LAN, VPN, or reverse proxy.
2. Require an exact `Host` of `localhost:<port>` or `127.0.0.1:<port>`. If `Origin` is present, require the corresponding HTTP origin.
3. Every `/api/*` route except `/api/login` requires the pairing cookie. Static frontend and `/assets/` files are public. The random token lives only in the installation's config dir; `pokadot pair` sends the login URL to `adb shell` over stdin rather than through PC process arguments.
4. POST API routes require `Content-Type: application/json`. Responses strip `Access-Control-*` and add `nosniff`, `Referrer-Policy: no-referrer`, and `X-Frame-Options: DENY`.
5. The client sends opaque button IDs and preference values, not command definitions. Commands, URLs, headers, check strings, args, haptics serials, and secrets must not be added to layout/SSE/client payloads. The deliberate exception is clipped output from a `notice = true` wait action. Logs can contain commands, URLs, and stderr; redact them before sharing.
6. Pairing is not protection against same-user/root processes, another localhost service visited by a paired browser (cookies are not port-scoped), or a malicious phone app binding the forwarded port while the tunnel is down.
7. Optional wireless ADB uses legacy unencrypted `adb tcpip`; in that mode ADB and forwarded plain HTTP cross the network without TLS. Keep the caveat in user-facing documentation and preference UI.

## HTTP and SSE surface

All `/api/*` routes below except login require pairing.

| Route | Purpose |
|---|---|
| `GET /`, static paths, `GET /assets/...` | Config-dir frontend and assets, with traversal protection. |
| `GET /api/login?token=...` | Validate token, set a year-long `HttpOnly`, `SameSite=Strict` cookie, redirect to `/`. |
| `GET /api/layout` | Pages, appearances, theme, flavor placement, sound URLs and haptics enabled flag; never action definitions or secrets. |
| `GET /api/state` | Snapshot containing only stateful button IDs. |
| `GET /api/events` | SSE stream. |
| `POST /api/press/<id>` | Run an action; unknown IDs return 404. |
| `GET /api/status` | Client count, layout version, OBS status and states for the CLI. |
| `GET /api/preferences` | Theme name and keypress-sound/haptics/flavor booleans. |
| `POST /api/preferences` | Exact `{ "key": ..., "value": ... }` preference update. |
| `GET /api/flavor/png` | Choose a random PNG/GIF/WebP sprite; 404 when disabled or none exist. `exclude` avoids the current name. |
| `GET /api/flavor/image/<name>` | Serve an allowed bare sprite filename from the configured folder. |
| `GET /api/sound/<name>` | Serve an allowed bare keypress clip filename. |

A press response contains `ok`, a short failure `reason` when applicable, and a `states` snapshot taken before the post-press rechecks. It can also contain a tracked/busy `state` hint and a `notice` object. The frontend does not apply that snapshot: SSE state events are authoritative and may be newer. Navigation is handled in the frontend.

SSE events are `snapshot`, change-only `state`, `layout`, and `settings`, with comment keepalives every 15 seconds. The frontend reconnects automatically.

### Generated Settings pages

The server appends three generated pages after user pages:

- `settings`: Back, Edit Files, conditional ADB transport switch, Keypress Sound, Keypress Vibration, Flavor Pet, and Themes.
- `settings-files`: Back plus fixed detached `xdg-open` actions for `config.toml` and `justfile`. File contents, commands, and paths are not sent to the phone.
- `settings-themes`: Back plus one preference key per installed theme.

The ADB key appears when recipe discovery finds `phone-adb-mode-toggle`; a missing/unreadable justfile or unavailable `just` binary hides it. Its state uses `phone-adb-wireless`, and its notice dialog shows recipe output. Sound/haptics toggles rewrite their respective `enabled` flags. Sound cannot be enabled when its configured folder has no supported clips. Sound/haptics/flavor toggles rewrite their respective `enabled` flags; the Flavor Pet toggle also re-fetches the pet on the phone (a disabled flavor answers 404 and hides it). Generated grids use two columns in portrait and six in landscape.

## Execution, state and integrations

- Just actions execute `just --quiet --justfile <config_dir>/justfile --working-directory <config_dir> <recipe> [args...]`; shell actions execute `bash -c`. Both use `asyncio.create_subprocess_exec` with a new session/process group.
- Wait mode captures stdout/stderr, enforces timeout, and kills the process group on timeout (SIGTERM, then SIGKILL after a grace period). Detach mode returns after spawn, discards output, and reaps children in the background.
- Identical process/command/just checks are deduplicated. Checks run concurrently; timeout or execution errors produce `unknown`. State pushes occur only on changes.
- Post-press rechecks are scheduled at roughly 0.3 and 1 second and update every button sharing the check; tracked state also updates immediately after detach. OBS state is event-driven rather than polled.
- OBS uses a hand-rolled obs-websocket v5 client over `aiohttp`, with authentication, reconnect backoff, initial state priming, and recording/streaming/scene/mute events. `IntegrationBase`/`Integration` define the extension contract in `integrations/base.py`.
- Keypress sound is decoded and played locally by the browser using Web Audio. Haptics are independent: the frontend uses `navigator.vibrate()` when available, and the server also launches best-effort `adb shell cmd vibrator_manager ...` for `/api/press` requests when `[haptics]` is enabled. Server haptics target Android 12+ and never block the action.

## Frontend rules

- Edit `frontend/index.html`, `app.js`, and `theme.css` directly. The server serves the **config-dir copy**, not the checkout copy. After changing shipped files covered by frontend sync, existing installations need `pokadot update-frontend` (or an explicit reset); restarting Python alone does not update them.
- `frontend_sync.FRONTEND_FILES` currently covers only `app.js`, `index.html`, and `theme.css`, and drives both stale detection and updates. Keep it in sync if those files change; see the limitations below for manifest/service-worker/icon coverage.
- Render the CSS grid from `/api/layout`, including orientation, explicit placement, per-state appearance, and control keys. Navigation uses a client-side back stack and remembers the last page in `localStorage` when available.
- Ordinary actions fire on pointer-down with stray-click/repress guards. Hold/double confirmation, press feedback, error flashes, optimistic OBS state, request timeouts, and response sequencing belong in `app.js`.
- There is no header bar or floating Back button. Back is a normal grid key. A long press in a bottom-corner empty gutter can open Settings without adding overlay chrome.
- Show boot/disconnect errors and notice dialogs accessibly; support reduced motion, wake lock where available, and automatic SSE reconnect. The service worker is network-first, bypasses `/api/`, and uses cache only as an offline fallback.
- Theme colors come from theme files/CSS variables. Do not hardcode palettes in JS. The frontend may measure cap luminance to choose readable ink.
- `frontend/icons/icon.svg` is canonical. `scripts/render-icons.sh` regenerates PNGs; the tray header is generated separately from the 32/48 PNGs. Never hand-edit generated images or `src/tray/tray_icons.h`.

## CLI, services, tray and packaging

`bin/pokadot` accepts `--config-dir` before or after the subcommand. `start`, `stop`, `toggle`, and `uninstall` are bash service operations; other commands go to the Python CLI.

- `init`, `run`, `validate`, `status`, `url`, `pair`, `open`, `logs`, `themes`, `haptics`, `doctor`, and `desktop` cover setup, runtime, pairing and diagnostics.
- `update-frontend` backs up and updates covered frontend files. `backup-config` creates a mode-0600 tar.gz with a SHA-256 manifest and excludes the pairing token; `restore-config` validates the manifest and checksums, and restores only listed regular files with safe relative paths.
- `start` initializes missing config/units and starts all three user units independently. `stop` disables/stops them without deleting config. `uninstall` removes user units/launchers and keeps config unless purge is requested.
- `scripts/tunnel.sh` maintains `adb reverse tcp:PORT tcp:PORT`, honors `ANDROID_SERIAL`, prefers an available Wi-Fi transport over USB, and reconnects after disconnects. It reads the port at process startup. When autolaunch is enabled it opens the plain deck URL, not the token-bearing login URL.
- All units are systemd **user** units tied to `graphical-session.target`. The tray remains separate so it can re-enable the server/tunnel. Its menu provides Enabled, Open config, and Exit; `[tray] enabled = false` makes the item Passive without stopping the helper.
- `scripts/doctor.sh` reports session, dependency, config, service, ADB and tunnel findings; it does not repair them.
- `packaging/release.sh` builds the source tarball and refreshes Arch package metadata. The PKGBUILD builds and ships the tray binary, so packaged runtime does not need a compiler. The current package version is 0.1.0; its `url = "https://example.invalid/pokadot"` remains a placeholder before publication.

## Current limitations and rough edges

These describe the code as it sits; fix them deliberately rather than documenting desired behavior as fact:

- `scripts/lib.sh:pokadot_prepare_install` prints a warning when validation fails but does not abort; `pokadot start` can still attempt to start units. Do not claim validation currently gates startup.
- The config watcher rebuilds state/integrations and broadcasts only when `content_version` changes. OBS and tray settings are excluded from that hash, so OBS-only edits may not restart the integration. Tunnel port changes require a tunnel restart. Justfile recipe-list changes, theme-shelf changes, and frontend files are not watched.
- Frontend stale detection/update covers only `app.js`, `index.html`, and `theme.css`. Manifest/service-worker changes are not covered; icon update copies missing icons but does not replace differing existing icons.
- `flavor.enabled = false` is checked by the random-sprite endpoint, but the direct `/api/flavor/image/<name>` route does not repeat that check.
- There is no dedicated generator script for `src/tray/tray_icons.h` after the source PNG icons change.
- There is no automated test suite or `tests/` directory. Validation and targeted smoke tests are the current verification gate.

## Development and verification

Keep changes modular and consistent with the existing stdlib+aiohttp/plain-JS design. Preserve the security and secret-serialization invariants. Add only targeted tests for critical behavior if needed; do not build a broad framework or introduce dependencies casually.

Use an isolated fresh install for verification:

```bash
cd /path/to/pokadot
tmp="$(mktemp -d)"
mkdir -p "$tmp/home"
HOME="$tmp/home" ./bin/pokadot --config-dir "$tmp/config" init
./bin/pokadot --config-dir "$tmp/config" validate
./bin/pokadot --config-dir "$tmp/config" run
```

`init` reports ADB status and may offer to install missing packages; use controlled PATH stubs when a fully hermetic check is required. Never point smoke tests at a real config, token, phone, OBS instance, systemd user session, or session D-Bus unless that interaction is explicitly intended.

For each change:

1. Run `validate` against the relevant throwaway config and report the actual result.
2. Smoke-test the changed path: foreground server plus authenticated API/SSE checks, frontend browser behavior, tray build/D-Bus checks, or shell syntax checks as appropriate.
3. Run `./scripts/build-tray.sh` when touching tray C++ or build logic; run `bash -n` for changed shell scripts.
4. State which real-hardware paths remain unverified (phone/ADB, audio, haptics, OBS, wake lock, PWA installation, KDE tray). Do not add personal verification history to this file.
5. Update `examples/`, `docs/GUIDE.md`, `docs/SECURITY.md`, and this file together when shipped defaults, user-visible behavior, or security properties change.
