# Pokadot Guide

A small Python server sits on your Linux PC. Your phone opens it as a web page over a USB `adb reverse` tunnel, so the deck is always a thumb away and the server itself never listens on your network. Press a button and the PC does the work: plays a sound, runs a recipe from your justfile, toggles OBS, calls a webhook. Buttons can also watch the world back — a process, a command's exit code, OBS's recording flag — and change colour while the thing is live.

No venv, no Docker, no build step. `config.toml` describes the deck; plain HTML/CSS/JS describes how it looks. The server binds `127.0.0.1` only and pairs one browser with a random token: run `pokadot pair` once after setup, and again after rotating the token. The cookie keeps the deck working across restarts.

Commands here are written `pokadot …`. From a checkout without installing the package, run `./bin/pokadot …` instead — it is the same program.

```
Phone (PWA in Firefox for Android or Chrome) --localhost:8765--> adb reverse (USB) --> PC 127.0.0.1:8765
pokadot (Python, aiohttp)
```

## The shipped deck

`examples/config.toml` is the default example config, and `init` copies it to `~/.config/pokadot/config.toml`.
Every active button in it works on a fresh install and touches nothing on the system:

```bash
pokadot init      # copy the example config, justfile, scripts, themes and frontend
pokadot validate
pokadot start
pokadot pair      # pair Firefox or Chrome on the phone over adb
```

It ships a greeting that shows its output in a dialog (`notice = true`), a desktop notification,
a five-second tracked task, an error-feedback demo, a file-exists state check, an HTTP demo key,
a soundboard page and Settings. Everything else — OBS actions and state, process and command
checks, inline bash, `ydotool` hotkeys, webhooks, theme controls, hold/double confirm, explicit
`pos`/`span` — is in the commented **Boilerplate** block at the bottom of that file: uncomment what
you want and run `pokadot validate`. Initialization never replaces an existing config. To try one
separately, use `--config-dir /path/to/throwaway-config` and `run` in the foreground; installed user
services still use their normal config location.

The **studio** theme pairs deep ink keycaps with citrus and sea-glass accents. Select it in
Settings → Themes after `init` copies missing themes, or set `[theme] name = "studio"`. The shipped
config selects it; the refreshed caps use softer corners and mixed-case labels without changing the
touch workflow.

Useful desktop commands:

```bash
pokadot pair                 # pair Firefox or Chrome on the phone over adb
pokadot open                 # open the deck in your browser
pokadot logs                 # last 80 journal entries across all three units
pokadot logs -f -n 150       # follow logs
pokadot themes               # marks the theme [theme] name selects
pokadot backup-config        # save the whole config dir to a .tar.gz in this directory
pokadot restore-config FILE  # verify a backup and restore it into ~/.config/pokadot
```

Logs may contain command stderr; redact them before sharing. To adopt the visual and accessibility changes in an existing installation, run `pokadot update-frontend`, then fully close and reopen the PWA. Your frontend is backed up first.

## Desktop controls example

`examples/desktop/` is an optional second example set, separate from the default
`examples/config.toml` and **not copied by `init`**. It wires up nontrivial desktop
services that need extra packages and a configured desktop, so it stays opt-in:

| Key | Recipes | Needs |
|---|---|---|
| Mic | `mic-mute`, `mic-muted` | `pactl` from PipeWire's `pipewire-pulse` or PulseAudio; mutes every capture source, not just the default. |
| Record Screen | `gsr-toggle`, `gsr-recording` | `gpu-screen-recorder` and `gpu-screen-recorder-ui` (`gsr-ui-cli`), with gsr-ui running. |
| Record Region | `gsr-region`, `gsr-recording` | Same as Record Screen; the first press asks you to select a region in gsr-ui's overlay. |
| Pause / Resume | `gsr-pause`, `gsr-paused` | Same as Record Screen; state comes from the recorder's journal, with a growth-hysteresis fallback. |
| EasyEffects | `easyeffects`, `easyeffects-gui-active` | `easyeffects`; the script uses its service socket and checks for its GUI render thread. |

The set includes a complete `config.toml`, `justfile` and `scripts/`. Try it in a
throwaway config dir without touching your installed deck:

```bash
tmp=$(mktemp -d)
cp examples/desktop/config.toml examples/desktop/justfile "$tmp/"
cp -r examples/desktop/scripts "$tmp/scripts"
cp -r frontend "$tmp/frontend"    # /usr/lib/pokadot/frontend for a package install
pokadot --config-dir "$tmp" validate
pokadot --config-dir "$tmp" run
```

If your normal server already uses port 8765, change `[server] port` in the
throwaway config first. To merge the controls into `~/.config/pokadot/`, copy
`examples/desktop/scripts/*.sh` into `scripts/`, append the recipe blocks from
`examples/desktop/justfile` (everything below its `set shell` line) to your
justfile, and copy the `[[page.button]]` blocks you want from
`examples/desktop/config.toml` into `config.toml`; then run `pokadot validate`.

Notes and overrides:

- **gsr-ui pause**: the recorder logs `gsr info: Paused` / `Unpaused` to the
  user journal immediately, so the pause key reacts in well under a second for
  the button, gsr-ui's hotkey and its UI. Without a journal the check falls back
  to output growth (3 s quiet to pause, 64 KiB to resume).
- **gsr-ui recording**: the state checks look for the recorder child writing a
  `Video_*` file; replay and stream runs stay off. gsr-ui must be running
  (`gsr-ui launch-daemon` or its autostart unit).
- **Mic**: `mic-mute.sh` mutes or unmutes every capture source through `pactl`
  (monitors excluded); `mic-muted.sh` is "on" while all of them are muted. It
  deliberately avoids Plasma's `mic_mute` global shortcut: that handler records
  only the devices it muted itself, so a source muted before the shortcut
  engaged stays muted through every later toggle, and any unmute or volume
  change of any source while engaged silently drops the global mute.
- **EasyEffects**: the GUI is toggled over `$XDG_RUNTIME_DIR/EasyEffectsServer`
  (`show_window` / `hide_window`) and detected by the `QSGRenderThread` thread;
  a future EasyEffects rename would need that pattern updated.

See `examples/desktop/README.md` for the full prerequisites, file list and
knobs. These recipes act on the real desktop (recordings, microphone,
EasyEffects), so test them with `pokadot validate` and a throwaway config first.

## Install

Pokadot needs **ADB** on the PC and **USB debugging** on the phone. Nothing works without both.

From the Arch repos you need `python` (3.11+), `python-aiohttp`, `just` and `android-tools`. The system tray is a small compiled C++ binary linked against `dbus` (both are base Arch packages); it needs no Python D-Bus modules. Optional: `pipewire`/`pipewire-pulse` for sound buttons, `libnotify` for the notification example, `ydotool` for hotkeys.

```bash
sudo pacman -S python python-aiohttp just android-tools pipewire pipewire-pulse ydotool
```

### Phone setup (do this first)

1. On the phone: **Settings → About phone → tap "Build number" 7 times** to unlock Developer options.
2. **Settings → System → Developer options → turn on "USB debugging"**.
3. Plug the phone in over USB and accept the **"Allow USB debugging"** prompt on the phone (tick "Always allow from this computer").
4. Check the PC sees it and it is authorized — the state must read `device`, not `unauthorized`:

```bash
adb devices
```

`pokadot init`, `pokadot doctor` and the package's install script all print these steps and report
whether a phone is connected and authorized.

### From the Arch package

`packaging/` holds a `PKGBUILD`, its `pokadot.install` script and `release.sh`. The package builds
from a source tarball (`source=("pokadot-$pkgver.tar.gz")` with a real `sha256sums`), never from
the checkout, so it is reproducible and distributable on its own. It installs the tree under
`/usr/lib/pokadot`, the three user units under `/usr/lib/systemd/user`, the launcher entries under
`/usr/share/applications` and `pokadot` / `pokadot-tray` in `/usr/bin`. Nothing is written to your
home directory at install time; the package's post-install script prints the ADB and USB-debugging
instructions and the commands below.

```bash
./packaging/release.sh --build   # pack the checkout, refresh checksums/.SRCINFO, then makepkg
cd packaging && makepkg -si      # build and install pokadot-<ver>-<rel>-x86_64.pkg.tar.zst
# or install a built package:  sudo pacman -U pokadot-0.1.0-1-x86_64.pkg.tar.zst

pokadot start                    # as your normal user: init + enable and start the services
pokadot doctor
pokadot pair                     # pair Firefox or Chrome on the phone over adb
```

After editing the program, `./packaging/release.sh` is the only step needed before rebuilding:
it reads the version from `src/pokadot/__init__.py` (`pokadot --version`), writes `pkgver`/`pkgrel`
into the PKGBUILD, packs the checkout into `packaging/pokadot-<pkgver>.tar.gz`, refreshes
`sha256sums` with `updpkgsums`, writes `.SRCINFO` and emits the distributable bundle
`packaging/pokadot-<pkgver>-<pkgrel>.src.tar.gz` (PKGBUILD + .SRCINFO + .install + source tarball).
`--bump major|minor|patch` bumps the version first, `--rel N` sets pkgrel for a packaging-only
change, `--build` also runs `makepkg`. For an external or AUR upload, point `source` at a release
URL (the PKGBUILD has a commented example) and rerun `updpkgsums`; `.SRCINFO` is already current.

Uninstall cleanly: `pokadot uninstall --purge` removes the user services, launcher entries and
config, then `sudo pacman -R pokadot` removes the package. The `.install` script prints the same
reminder before removal, and `post_upgrade` reminds you to restart the services.

### From the checkout

No install step is needed: `./bin/pokadot` runs straight from the checkout (the commands in this
guide are written `pokadot`; add the `./bin/` prefix when you have not installed the package).

```bash
./bin/pokadot start    # first run: init, then enable and start the user services
./bin/pokadot stop     # disable and stop the services (config and units stay)
./bin/pokadot uninstall
./bin/pokadot doctor
./bin/pokadot status
./bin/pokadot themes
./bin/pokadot pair
```

`pokadot --help` lists every subcommand; `start`, `stop`, `toggle` and `uninstall` run in bash and
the rest in Python. `--config-dir PATH` works before or after the subcommand.

`pokadot start` is the one-step installer. When `~/.config/pokadot/` or the unit files are
missing it runs `init` first, then reloads the systemd user manager and enables and starts the
server, tunnel and tray units. An existing config is never overwritten, so running it again is
just a restart. The tunnel unit needs `adb` and a USB phone; the server unit does not. The tray
unit stays running and hides its icon while `[tray] enabled` is false (it defaults to true).

`init` alone still works if you want to set things up without starting anything. It creates
`~/.config/pokadot/` from the examples, copies the default frontend, the shipped themes, the
justfile with every example recipe and its `scripts/` folder of bash recipe scripts, and a first
flavor sprite, and renders all three unit files into `~/.config/systemd/user/` (a packaged install
ships them in `/usr/lib/systemd/user/` instead, and `init` leaves those alone).

`init` also checks for `adb`, offers to install `android-tools` with pacman when it is missing, and
prints the phone's USB-debugging steps plus whether a device is connected and authorized.

Pairing is a one-time step, covered in **Pair the phone (first run)** below.

### Pair the phone (first run)

The server creates `~/.config/pokadot/token` on first start. The tunnel still opens
`http://localhost:<port>` on the phone when you plug it in, but that page has no cookie yet: it says
"Not paired: run `pokadot pair`". Pair once and it stays paired for a year.

```bash
pokadot pair
```

`pair` sends a one-time login URL over adb, feeding it to `adb shell` over stdin so the token never
appears in the PC's process list. It tries Firefox for Android first, then Chrome, always naming the
package explicitly so another app cannot claim the URL. The browser that opens sets an `HttpOnly`,
`SameSite=Strict` cookie; from then on autolaunch, server restarts and PWA reopens need no further
handshake. Use the browser's menu → **Add to Home screen** to install it.

To skip the search, pick one:

```bash
pokadot pair --browser firefox    # Firefox for Android
pokadot pair --browser chrome     # Chrome
```

`--browser firefox` also tries the F-Droid Firefox build. For any other browser, pass its exact
package with `--package <package>`. Pair a second browser by running `pair` again with its flag:
each browser gets its own cookie.

With several phones attached, set `ANDROID_SERIAL` or pass `--serial`. If `pair` says the phone did
not open the URL, it prints the adb message with the token redacted and the packages it tried; that
line names the real cause. Check `adb devices` says `device` and that `pokadot-tunnel.service` is
running. To test a launch without the token, run
`printf "am start -a android.intent.action.VIEW -d 'http://localhost:<port>/' -p org.mozilla.fenix\n" | adb shell`.

For a desktop browser, run `pokadot url` and paste the printed URL into that browser once. The
token lives only in `~/.config/pokadot/token` (mode 0600) and in that URL — never in `config.toml`. To
rotate, delete the token file, restart the server and pair the browsers again.

`init` (and `pokadot start`) also drops two **KDE application-menu entries** into
`~/.local/share/applications/`: *Pokadot Toggle* (start or stop the services) and *Pokadot
Uninstall*, with the app icon. They call this checkout by absolute path, so if you move the repo run
`pokadot desktop` to re-point them (or `pokadot desktop --remove`). They appear in
Kicker/KRunner under their names, and you can add either to the panel as a shortcut. A packaged
install ships the same entries in `/usr/share/applications`, so `init` leaves them to pacman.

To stop everything, `pokadot stop` disables the services. `pokadot uninstall` also
deletes the unit files and the launcher entries; `--purge` deletes `~/.config/pokadot/` without
asking, `--keep-config` skips the prompt. Packages are yours to remove.

## Backup and restore

`pokadot backup-config` packs everything you can customise — `config.toml`, `secrets.toml`,
`themes/`, `flavor/`, `sounds/`, `justfile`, `scripts/`, `frontend/` and `assets/` — into
`pokadot-backup-<host>-<timestamp>.tar.gz` in the current directory (pass a path to name it
yourself). The archive is created with mode 0600 because `secrets.toml` travels inside it in
plain text; timestamped `frontend.bak-*` copies and the pairing `token` are left out. After a
restore into a fresh config, start the server and run `pokadot pair`.

The archive carries a `pokadot-backup.toml` manifest at its root: format name, version, creation
time, host, and a sha256 plus size for every file. `pokadot restore-config FILE` checks that
manifest and every checksum before touching anything, and rejects an archive with a missing,
malformed or mismatching manifest, an unlisted file, or a path that would escape the config
directory. If the config directory already has files it asks `Overwrite with the backup? [y/N]`
(`--yes` skips the question); matching files are replaced and unrelated files are left alone.
`secrets.toml` is restored with mode 0600. Run `pokadot validate` afterwards, and restart
the services so the server picks up the restored config.

## Configure

`~/.config/pokadot/config.toml` is validated on load and hot-reloaded about a second after you
save. A bad edit is rejected with the exact key path, and the last good config keeps running. Keep
the directory elsewhere by setting `POKADOT_CONFIG_DIR` or passing `--config-dir` (the lower-case
`pokadot_CONFIG_DIR` is accepted as a legacy alias; pick one and stay with it).

Next to it lives `~/.config/pokadot/justfile` — the recipe file every command button runs
through. `just` reads it fresh on every press, so recipe edits apply instantly with no reload;
a recipe referenced by config but missing from the justfile is a load error. The shipped recipes
are one-line wrappers around bash scripts in `~/.config/pokadot/scripts/`, so each script can be
read, edited and run on its own. The repo's `examples/justfile` and `examples/scripts/` document
every shipped recipe, including how the microphone and the phone's ADB transport buttons work.

```toml
[server]
port = 8765

[tunnel]
autolaunch = true                 # open the deck on the phone after remapping

[tray]
enabled = true                    # show a KDE system tray icon

[theme]
name = "studio"                   # which file in themes/ to apply

[integrations.obs]                # optional; remove to disable OBS
host = "127.0.0.1"
port = 4455
password = "${secrets.obs_password}"

[[page]]
id = "home"                       # the first page is home
columns = 4
rows = 3
landscape = { columns = 6, rows = 2 }

  [[page.button]]
  id = "sound-slam"               # globally unique; the phone sends only this
  label = "Slam"
  icon = "🔊"                      # path under assets/, or an emoji
  color = "#2c2d30"
  action = { recipe = "play-sound", args = ["sounds/slam.ogg"], mode = "detach", on_repeat = "restart" }
  state = { check = "tracked" }
  [page.button.appearance.on]
  color = "accent_live"
```

That press runs the `play-sound` recipe from `<config dir>/justfile` (copied
there by `init` from `examples/justfile`) with `sounds/slam.ogg` as its argument:

```just
play-sound file:
    @scripts/play-sound.sh {{quote(file)}}
```

One script, `<config dir>/scripts/play-sound.sh`, plays any clip you pass it. It keeps the path
inside the config dir, checks the file is a readable audio file, then `exec`s `pw-play` (or
`paplay` when PipeWire's player is absent):

```bash
#!/usr/bin/env bash
set -uo pipefail

clip=$1
...
exec pw-play "$clip"
```

To add a clip, drop the file in `<config dir>/sounds/` and add another button with the same
recipe and a different `args` entry — there is no per-clip script or recipe:

```toml
[[page.button]]
id = "sound-beep"
label = "Beep"
action = { recipe = "play-sound", args = ["sounds/beep.ogg"], mode = "detach", on_repeat = "restart" }
state = { check = "tracked" }
```

Edit the justfile or the script freely — the next press uses the new definition, no restart.
A button is an `id`, a look, and exactly one action. The action decides what the press does and
what counts as success:

| `type` | Fields | Succeeds when |
|---|---|---|
| `just` (default) | `recipe` (a recipe from `<config dir>/justfile`), `args` (optional list of arguments passed to that recipe), `mode` = `wait`\|`detach`, `timeout` (default 10, wait only), `on_repeat` = `ignore`\|`restart`\|`parallel`, `min_interval` | the recipe exits 0 (`wait`), or was spawned (`detach`) |
| `shell` | `run` (inline bash), same fields as `just` | exit 0 (`wait`), or spawned (`detach`) |
| `http` | `url`, `method` (default GET), `headers`, one of `json`/`body`, `timeout` | 2xx response |
| `obs` | `request` (an obs-websocket v5 request), `data` | `requestStatus.result == true` |
| `nav` | `to` = page id \| `"back"` \| `"home"` \| `"settings"` | always; handled on the phone, no request |
| `preference` | `set` = `"theme.name"`, `"keypress-sound.enabled"`, `"haptics.enabled"` or `"flavor.enabled"`; `to` = a theme name or `"next"`\|`"prev"`\|`"reset"` for the theme, `"toggle"` for the three booleans | the change was valid and the matching line in `config.toml` was rewritten |

`type` may be omitted and defaults to `just`: `action = { recipe = "hello" }` runs that recipe
through `just` with the justfile's directory as working directory. A recipe that takes a parameter
gets it from `args`: `args = ["sounds/slam.ogg"]` passes one argument, quoted by `just` and kept
server-side (it never reaches the phone). Recipes are validated at load:
a referenced recipe that is missing from the justfile (or a missing justfile) is a load error.
Use `type = "shell"` for a one-off inline command that is not worth a recipe. Both kinds share the
detach/restart semantics: the recipe's (or shell command's) process group is killed on restart and
after a timeout.

`wait` blocks the press until the command finishes, so the phone learns immediately whether it
worked. `detach` returns at once and leaves the command running; pair it with
`state = { check = "tracked" }` to show whether it is still alive. `on_repeat` answers "what if I
press again while it is running?" — ignore the press, kill and restart, or run a second copy.
`min_interval` refuses presses that arrive too close together, and presses of one button are
serialized anyway, so two taps cannot run the same command twice.

A state check answers "is it on?" in the background and never blocks a press:

| `check` | Fields | `on` when |
|---|---|---|
| `tracked` | only with `shell`/`just` + `detach` | that button's process group is alive |
| `process` | one of `name` (`pgrep -x`) or `pattern` (`pgrep -f`), `interval` | pgrep exits 0 |
| `command` | `run`, `interval`, `timeout` (default 2) | exit 0 |
| `just` | `recipe`, `interval`, `timeout` (default 2) | the recipe exits 0 |
| `obs` | `source` = `recording` \| `streaming` \| `scene:<name>` \| `mute:<input>` | OBS says so, by event |

Identical checks are deduplicated and run once per cycle. A hung check becomes `unknown` rather
than stalling the deck, and OBS-fed states read `unknown` while OBS is disconnected. After a press
the server re-checks the button immediately instead of waiting for the next poll, and the response
carries the fresh state, so the button never lags behind your thumb.

Add `confirm = "hold"` (press and hold about 600 ms) or `confirm = "double"` (tap twice) to guard a
destructive button. `[page.button.appearance.<on|off|unknown>]` overrides `label`, `icon`,
`color` and `sublabel` (an optional smaller read-out line under the label) per state; `error` is the red flash after a failed press. Buttons without `pos` flow into
the grid in config order; `pos = [row, col]` and `span = [rows, cols]` place them by hand.

A `color` is either a hex literal or the name of a theme colour (`accent_live`, `accent_focus`,
`accent_readout`, `on`, `error`, `chassis`, `chassis_shade`, `keycap`, `keycap_pressed`). The two
legacy underglow names (`underglow`, `underglow_core`) are still accepted but paint nothing — the
underglow was retired, so do not reach for them in a new config. A name follows the active
palette, so `color = "accent_live"` restyles with the theme while a literal hex looks the same in
every theme — use the name for a state colour you want the theme to own.

## Settings on the phone

There is a built-in **Settings** page. It is generated by the server, not by `config.toml`, so it
works on a fresh install and can never be edited away:

- **Themes ›** — its own picker page, one key per installed theme with the active one lit;
  tap one to switch, and **Back** returns to Settings
- **Edit Files ›** — its own submenu with **config.toml** and **justfile** keys. Either key
  opens that file on the PC with `xdg-open`, using KDE's default application; file contents are
  never sent to the phone. Valid config changes hot-reload within about a second, invalid edits
  leave the last good config running, and justfile edits apply on the next press. **Back**
  returns to Settings
- **Keypress Sound** and **Keypress Vibration** — toggles for `[keypress-sound] enabled` and
  `[haptics] enabled` in `config.toml`: each key lights while its flag is true and prints the
  live state (`STATE: ON` / `STATE: OFF`) beneath its label. A press flips the flag, appending
  the table if you deleted it; enabling the sound with no clips in the keypress folder is
  refused instead of breaking the config load
- **Flavor Pet** — a toggle for `[flavor] enabled`, same lighting and sublabel behaviour as the
  two above. Turning it off hides the pet immediately; turning it back on fetches a fresh sprite
- **Switch Wireless/USB Mode** — appears when your justfile defines `phone-adb-mode-toggle`
  (the shipped example does): one tap moves the phone between ADB-over-USB and ADB-over-Wi-Fi,
  the key lights while the phone is on Wi-Fi, and the press shows the recipe's step-by-step
  output in a message dialog so a failed negotiation says why. Wi-Fi mode uses the legacy,
  unencrypted `adb tcpip 5555`: while it is on, the ADB session and the deck's plain-HTTP traffic
  cross your Wi-Fi in the clear. See **Security** below; stay on USB on networks you do not trust
- **Back** returns to the page you came from

The Settings, Edit Files and Themes pages are two columns in portrait and six in landscape, so
their text keys stay readable either way.

Two ways in: wire a key to it with `action = { type = "nav", to = "settings" }` (the example
config has one), or **long-press a bottom corner of the deck** (empty gutter space, about 800 ms),
which needs no key at all. A theme change rewrites only the `name` line under `[theme]` in
`config.toml` (atomically, comments and every other line untouched), so there is one config file
and the edit shows up in your editor straight away. `reset` deletes that line so the default
`theme.css` look applies. **Edit Files** opens the same `config.toml` or `justfile` in the PC's
desktop editor. You can also put theme preferences on a key yourself:

```toml
[[page.button]]
id = "next-theme"
label = "Theme"
action = { type = "preference", set = "theme.name", to = "next" }
```

`to` is a theme name (`to = "graphite"`) or one of `next`, `prev`, `reset`.
A `preference` key on your own page behaves like a control: it shows the live value
(`theme: graphite ›` for `next`), drops its configured icon, and lights when it reports the
active theme.

## System tray

`[tray] enabled` defaults to true, which shows a KDE StatusNotifierItem; set it to false to hide the icon.
`pokadot start` installs and starts `pokadot-tray.service`; the helper keeps running while the
setting is false, so flipping the setting in `config.toml` shows or hides the icon within a second.
For a foreground run, use `pokadot-tray` (from a checkout, `./bin/pokadot-tray`).

Right-click the icon for:

- **Enabled** — a checkbox that enables and starts, or disables and stops, `pokadot.service` and
  `pokadot-tunnel.service`. The tray helper itself keeps running, so you can turn the deck back on.
- **Open config** — opens `config.toml` with `xdg-open`, the same handler the deck's Edit Files
  keys use.
- **Exit** — quits the tray helper. The services keep running; start it again with
  `systemctl --user start pokadot-tray.service` or `pokadot start`.

The tray helper re-reads `config.toml` every second; an
invalid edit is logged and the last good settings stay in effect. KDE may put a newly registered
item in the hidden-items popup (the tray arrow); open System Tray Settings → Entries and set
`pokadot` to Always Visible if you want it pinned. To stop the helper process entirely, use
`systemctl --user disable --now pokadot-tray.service` (or `pokadot stop`).

## The look

The look lives in a theme file, not in `config.toml`. `config.toml` only names it:

```toml
[theme]
name = "ep133"
```

That applies `~/.config/pokadot/themes/ep133.toml`, which owns every colour. A theme file is a flat
document:

```toml
chassis = "#d5d6d8"               # chassis base, also the PWA status bar
chassis_shade = "#b8babc"         # darker chassis shade at the bottom
accent_live = "#9c4826"           # live ring and top rail
accent_focus = "#2f6f6b"          # armed/focus ring and bottom rail
accent_readout = "#e0c48a"        # LCD readout text
keycap = "#1f2124"                # keycap body for buttons without their own colour
keycap_pressed = "#63483c"        # flat fill while the key is pressed
on = "#cf8a5f"                    # active key: border and a 14% fill wash
error = "#a83c34"                 # failed press flash
```

Two more names, `underglow` and `underglow_core`, are still accepted in a theme file so an old
copy does not fail to load, but the underglow they coloured was retired and they paint nothing.
The shipped themes still carry them for compatibility; leave them out of new themes.

Every key is optional: a theme file may set three colours and nothing else, and anything it omits
keeps the `theme.css` default. Names describe the role (`accent_live`, `keycap_pressed`...), not
the hue, so a palette keeps its meaning if you change it. `keycap_pressed` is the flat fill a key
takes while depressed; its stylesheet default is a 12% white mix over `keycap`. The older
`keycap_highlight`, `keycap_rise` and `keycap_fall` keys belonged to the retired gradient ramp and
are now unknown-key errors; delete those lines if you copied an old theme.

The theme is hot-reloaded: edit the file and the deck restyles about a second later, and switching
`[theme] name` to another file applies it without a restart. Only the theme you name is watched, so
keeping a shelf of themes in `themes/` costs nothing. `pokadot themes` lists what is installed and
marks the active one; `pokadot validate` reports a missing theme or a bad key with its full path.
Every theme in `examples/themes/` is installed by `init`; `pokadot themes` lists the shelf. `init`
never overwrites a theme file, so an existing install keeps its old copy: to adopt a refreshed
palette, copy the file from `examples/themes/` over `~/.config/pokadot/themes/` (or delete it there
and re-run `init`).

Everything else — radius, gap, font, press animation — lives in
`~/.config/pokadot/frontend/theme.css`, which you can edit freely. `app.js` holds the grid, pages,
presses and SSE; it never hardcodes a colour. A colour key in `config.toml` is a load error that
tells you to move it into the theme file.

The default look is a flat hardware panel: a light grey chassis, charcoal keycaps separated by a
1 px hairline (no gradients, no shadows), press feedback is a fill change toward the theme's
`keycap_pressed`, state reads as a colour change on the whole key (the theme's `on` border and a
14% fill wash when live), and lettering flips automatically for pale keycaps. The disconnect and
boot-error panels are little black LCD modules with monospace read-out text. The state colours
(`on`, `error`) are theme keys too: every shipped theme picks its own, and a theme that omits them
falls back to the stylesheet defaults. `prefers-reduced-motion` is honoured; the
live-state fill and control-key bezel use `color-mix()` (modern Chrome on Android supports it).

The shipped shelf is deliberately quiet: each theme owns its keypress colours (`keycap_pressed`
and `on`) as well as its palette, so a press never falls back to the same amber in every theme.

There is no header and no page title: the grid starts at the top of the screen and fills it. A
2 px solid I/O-rail hairline runs along the top edge (`accent_live`) and the bottom edge
(`accent_focus`) — static theme colours, no animation, no per-frame paint. Back is an
ordinary grid button you wire yourself with
`action = { type = "nav", to = "back" }`.

There is nothing to migrate: colours belong in a theme file and the flavor-pet settings belong in
`config.toml`'s `[flavor]` section, so a file that puts either in the wrong place fails to load and
names the key to move. Copy `examples/config.toml` over your `config.toml` (your secrets live in
`secrets.toml`), copy your colours into a theme file under `~/.config/pokadot/themes/`, run
`pokadot update-frontend`, and fully close and reopen the installed PWA.

**Flavor pet.** Drop transparent PNGs (including animated GIFs and WebPs) into
`~/.config/pokadot/flavor/` — or whichever folder `[flavor] folder` names — and one is chosen at random
each time the page loads, parked in a bottom corner. `init` seeds one sample sprite, so a fresh install
already has one. The `flavor/` folder in the checkout is only a staging area; the server reads the
config-dir copy. Sizing and side come from the `[flavor]` section in `config.toml`, with a
`portrait` block and a `landscape` block (the same two keys each: height percent and pinned edge),
plus `opacity` as a percentage (`0`, the default, leaves the pet fully opaque; `40` makes it
partly see-through), and hot-reload when you turn the phone. `enabled = false` hides the pet
entirely, and `cycle_seconds = 10` crossfades to another random sprite every ten seconds. With no
folder or no sprites, nothing is drawn and nothing complains.

**Keypress sound.** `[keypress-sound]` plays a short clip on the phone every time you press a key —
the PC stays silent, so the deck answers in the hand instead of across the room. `folder` names the
folder of clips, relative to the config directory (default `sounds/keypress`, which `init` fills with
the shipped clips; `.ogg`, `.mp3`, `.m4a`, `.wav` or `.flac`), and one of them is picked at random on
every press. `volume` is 0 to 1, and `enabled = false` (or deleting the section) turns it off. The
clip is served by the server and played by the browser, so the first press after a page load may be
a hair behind the second. Clips dropped into the folder are picked up on the next layout reload,
with no restart.

**Keypress haptics.** `[haptics]` buzzes the phone's motor on the same press. Firefox for Android
has no working Vibration API (`dom.vibrator.enabled` is off by default and the Android permission
path never grants it), so the server does it over adb — the phone is already attached for the
tunnel — with `adb shell cmd vibrator_manager synced -f oneshot 100`, which needs Android 12 or newer.
Chrome Android vibrates from the page instead. `duration_ms` (1 to 1000, default 100) is the buzz
length, `serial` pins one adb device when several are attached, and `bypass_settings` (default
true) keeps the buzz alive in silent and Do Not Disturb. Run `pokadot haptics` (optionally with
`--duration MS`) to fire one buzz and check the settings, argv and adb result. Haptics are
independent of the keypress sound: `[haptics] enabled` alone decides, so you can buzz with no
sound (delete the `[keypress-sound]` section or set its `volume` to 0) and silence the buzz while
keeping the click. Presses are silent while the phone is disconnected from adb, and the first
failure is logged once instead of on every tap.

The stacking order is:

| `z-index` | Layer |
|---|---|
| `0` | chassis |
| `1` | deck and buttons |
| `3` | flavor pet |
| `10` | disconnect and boot overlays |
| `11` | notice dialog |

## Security

The server runs shell commands, so access is deliberately restricted:

- it binds **`127.0.0.1` only**; the phone arrives through `adb reverse`, never the LAN
- requests whose `Host` is not `localhost:<port>` or `127.0.0.1:<port>` get 403 (DNS rebinding)
- requests with a foreign `Origin` get 403 (CSRF), and POST demands `Content-Type: application/json`
- the phone only ever sends a **button id**; commands, URLs, headers and secrets never appear in a
  response, an SSE event or a frontend file
- every `/api/*` route except `/api/login` needs the pairing cookie; static files stay public. A wrong
  cookie or token gets 401. The token is one random file (`~/.config/pokadot/token`, mode 0600), not
  an account, and `pokadot pair` keeps it out of the PC's process arguments

This stops other phone apps, other local users and sandboxed processes from pushing buttons. It does
not stop processes running as you or root, nor another `localhost` page in a paired browser (cookies
are not port-scoped), and it is not enough for a LAN, VPN or reverse proxy. Keep it on loopback.

Two more limits are worth knowing, because neither is covered by "it binds loopback":

- **The phone is a shared port.** `adb reverse` makes `localhost:<port>` on the phone reach the
desktop. Other apps on the phone cannot call `/api/*` without the cookie, but while the tunnel is
down another app can bind that port and answer instead — the browser then talks to that app, and a
`pokadot pair` run in that window would hand it the login URL and the token in it. Treat the
tunnel as a transport, not a trusted one, and pair while the tunnel is up.
- **Wireless ADB is not encrypted.** The optional **Switch Wireless/USB Mode** key runs
  `adb tcpip 5555`, the legacy ADB transport with no TLS (Android 11+'s *Wireless debugging*
  pairing is a different, encrypted protocol and is not what this uses). In that mode the phone's
  adbd listens on its Wi-Fi address, and the forwarded deck — plain HTTP, with the pairing cookie
  on every request — crosses your network in the clear, readable and injectable by anyone on the
  same Wi-Fi. ADB still asks for an authorised key, so a new host needs your confirmation on the
  phone, but a passive sniffer needs nothing. Stay on USB on networks you do not control; the
  Settings key switches back (`adb usb`) and the tunnel re-maps on its own.

## Host notes

**Sound.** `pw-play <file>` plays through PipeWire. Getting that sound into OBS needs a virtual
sink in your audio setup; pokadot does not configure it.

**Hotkeys.** `ydotool` sends raw keycodes and is layout-dependent — good for hotkeys and macros,
not for typing text. Arch's package ships a user unit, so
`systemctl --user enable --now ydotool.service` is enough, and your user must be in the `input`
group (log in again afterwards). `pokadot doctor` checks both. Ctrl+C is
`ydotool key 29:1 46:1 46:0 29:0`.

**Microphone mute.** The `mic-mute` recipe mutes or unmutes every capture source through `pactl`
(monitors excluded), and `mic-muted` reports the real flags, so `on` means muted and the button
follows mutes from the Plasma applet, `wpctl` or the hardware switch. All-or-nothing: while any
source is unmuted, a press mutes them all; once every source is muted, a press unmutes them all,
which also clears a half-muted system. It does not fire Plasma's `mic_mute` shortcut: that handler
remembers only the devices it muted itself, so anything muted beforehand (by EasyEffects, a
previous session, `wpctl`) stays muted forever and the shortcut drops its own global mute as soon
as any source is unmuted or changes volume. It is not wired in the shipped config: uncomment the
`mic` button in the Boilerplate block to use it.

**OBS from the shell.** `obs-cmd` is optional; the built-in `obs` action is better.

## When something is wrong

```bash
pokadot validate      # check config.toml without starting the server
pokadot doctor        # session env, ydotool, audio, adb, python, tray, tunnel
pokadot status        # server up? tunnel up? clients? OBS?
journalctl --user -u pokadot.service -f
```

If the deck says "Not paired: run `pokadot pair`", the API is up but this browser has no cookie:
run `pokadot pair` (or paste the URL from `pokadot url`), then come back to the page. `pokadot
status` says "up … but not paired" in the same case. An install whose frontend predates this message
needs `pokadot update-frontend` and a full PWA reopen before it can show it. If `pair` itself
fails, see **Pair the phone (first run)** above.

If the phone says "disconnected, retrying", check that `adb devices` reports `device` (not
`unauthorized`) and that `pokadot-tunnel.service` is active. The mapping is re-applied after you
unplug and replug.

If a frontend change does nothing — even after a restart — your `~/.config/pokadot/frontend/` is
older than the server. `pokadot status` says `frontend: stale (...)`;
`pokadot update-frontend` backs it up and copies the new files. Then fully close and reopen
the installed PWA, because a plain refresh can keep the old page alive.

If the tray icon is missing, check that `[tray] enabled = true` and that `pokadot-tray.service` is running:
`journalctl --user -u pokadot-tray -f` shows the reason. If you chose Exit in the menu, start it
again with `systemctl --user start pokadot-tray.service`.

## Under the hood

The phone talks to a small JSON API: `/api/login` sets the pairing cookie, which every other `/api/*`
route requires. `/api/layout` carries pages and buttons, `/api/state` and `/api/events` (SSE) carry
live state, `/api/press/<id>` runs a button, `/api/preferences` holds the current theme,
`/api/sound/<name>` serves the keypress clip, and `/api/status` is for the CLI. Commands and
secrets never leave the server.

The tray is a separate helper program: it exports `org.kde.StatusNotifierItem` and a
`com.canonical.dbusmenu` menu over the session bus, reads only `[tray] enabled` from
`config.toml`, and embeds its icon, so it needs neither Python nor a running server. It is started
by `pokadot-tray.service` and keeps running whether or not the icon is shown.
