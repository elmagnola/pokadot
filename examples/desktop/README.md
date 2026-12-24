# Desktop controls example

An optional set of nontrivial recipes that drive desktop services from the
phone:

| Button | Recipe | What it does | Needs |
|---|---|---|---|
| Mic | `mic-mute` / `mic-muted` | Toggles the default microphone's mute through KDE's global shortcut; lights while muted. | KDE Plasma, `qt6-tools` (`qdbus6`), and `pactl` from PipeWire's `pipewire-pulse` or PulseAudio. |
| Record Screen | `gsr-toggle` / `gsr-recording` | Starts/stops a fullscreen recording and lights while it is recording. | `gpu-screen-recorder`, `gpu-screen-recorder-ui` (`gsr-ui-cli`), with gsr-ui running. |
| Record Region | `gsr-region` / `gsr-recording` | Same, but for a region recording. Shares the recording state check. | Same as Record Screen. |
| Pause / Resume | `gsr-pause` / `gsr-paused` | Pauses/resumes the active recording; lights while paused. | Same as Record Screen, plus the recorder's journal for instant state (fallback works without it). |
| EasyEffects | `easyeffects` / `easyeffects-gui-active` | Shows/hides the EasyEffects GUI window; lights while it is open. | `easyeffects` (the audio service stays running either way). |

These are **not** copied by `pokadot init`: they need extra packages and a
desktop configuration, and they act on the real desktop. The default example
(`examples/config.toml`) stays safe to install anywhere.

## Files

```text
examples/desktop/
  config.toml       complete example deck with the five controls + Settings
  justfile          recipes for those controls
  scripts/
    gsr-common.sh             shared gsr-ui helpers
    gsr-toggle.sh             fullscreen start/stop
    gsr-region.sh             region start/stop
    gsr-recording.sh          recording state check
    gsr-pause.sh              pause/resume action
    gsr-paused.sh             paused state check (journal + fallback)
    mic-mute.sh               KDE mic-mute shortcut
    mic-muted.sh              default-source mute check
    easyeffects.sh            EasyEffects show/hide
    easyeffects-gui-active.sh EasyEffects window state check
```

## Try it in a throwaway config

```bash
tmp=$(mktemp -d)
cp examples/desktop/config.toml examples/desktop/justfile "$tmp/"
cp -r examples/desktop/scripts "$tmp/scripts"
cp -r frontend "$tmp/frontend"    # or /usr/lib/pokadot/frontend for a package install
./bin/pokadot --config-dir "$tmp" validate
./bin/pokadot --config-dir "$tmp" run
```

If your normal pokadot server is already using port 8765, change `[server]
port` in the throwaway `config.toml` (or stop the main server) before running
this one. The throwaway server has its own pairing token; `pokadot
--config-dir "$tmp" url` prints its login URL. Pairing the phone with a
throwaway server on the same port replaces the browser cookie for that port, so
use a different port or re-pair the main deck afterwards.

## Merge into an existing installation

```bash
cp examples/desktop/scripts/*.sh ~/.config/pokadot/scripts/
chmod +x ~/.config/pokadot/scripts/*.sh
# Append the recipes from examples/desktop/justfile (everything below its
# `set shell` line) to ~/.config/pokadot/justfile, then copy the [[page.button]]
# blocks you want from examples/desktop/config.toml into your config.toml.
./bin/pokadot validate
```

The `mic-mute.sh` / `mic-muted.sh` copies are the same scripts as the default
`examples/scripts/`; keeping them in this folder lets the example run on its
own.

## Prerequisites and knobs

### gsr-ui recording and pause

- Install `gpu-screen-recorder` and `gpu-screen-recorder-ui` (both are in the
  Arch `extra` repository; `gsr-ui-cli` comes from the UI package).
- Keep gsr-ui running as a user service or autostart entry (`gsr-ui
  launch-daemon`). The recipes talk to it through `gsr-ui-cli`; the gsr-ui
  window can stay hidden.
- The state checks look for gsr-ui's recorder child writing a `Video_*` file
  (`-o <save dir>/Video_<date>.<ext>`). Replay and stream runs have no such
  output and stay off. If your gsr-ui build names recordings differently,
  update the `Video_` pattern in `gsr-common.sh` and `gsr-paused.sh`.
- Region recording uses gsr-ui's interactive region selection: the first press
  asks you to pick a region in the gsr-ui overlay (pressing again cancels), and
  the recorder then runs with `-w region` and the same `Video_*` output.
- Pause state is read from the recorder's user-journal lines `gsr info: Paused`
  / `gsr info: Unpaused`, which appear immediately for the button, gsr-ui's
  hotkey and its UI. If the journal is unavailable, `gsr-paused.sh` falls back
  to output-growth hysteresis (3 s quiet to pause, 64 KiB growth to resume), so
  it still works without systemd but takes a few seconds.
- Pausing before the recorder's first flush leaves an 80-byte output file; the
  journal path handles that correctly (the old growth-only check could not).

### Microphone

- `mic-mute.sh` invokes KDE Plasma's `mic_mute` global shortcut in the `kmix`
  component via `qdbus6` (or Plasma 5's `qdbus`). Override the names if your
  binding differs:
  - `POKADOT_MIC_COMPONENT` (default `kmix`)
  - `POKADOT_MIC_SHORTCUT` (default `mic_mute`)
- On a non-KDE desktop, replace `mic-mute.sh` with the direct mixer command,
  e.g. `pactl set-source-mute @DEFAULT_SOURCE@ toggle` or `wpctl set-mute
  @DEFAULT_AUDIO_SOURCE@ toggle`.
- `mic-muted.sh` uses `pactl get-source-mute @DEFAULT_SOURCE@`; it needs
  PipeWire's `pipewire-pulse` or PulseAudio.

### EasyEffects

- Install `easyeffects`. The script starts the service in `--service-mode` if
  the socket is missing, waits for `$XDG_RUNTIME_DIR/EasyEffectsServer`, then
  sends `show_window` / `hide_window` over the socket (using `python3`, already
  required by pokadot).
- The "open" state check looks for the `QSGRenderThread` thread in the
  `easyeffects` process. If a future EasyEffects release renames that thread,
  update the pattern in `easyeffects.sh` and `easyeffects-gui-active.sh`.
- Flatpak or otherwise sandboxed EasyEffects builds may expose the socket at a
  different path; adjust `runtime_dir`/`socket` in `easyeffects.sh` accordingly.

## Verification

```bash
for f in examples/desktop/scripts/*.sh; do bash -n "$f"; done
./bin/pokadot --config-dir /tmp/pokadot-desktop validate
```

Nothing in this example reads secrets or personal paths; everything resolves
relative to the config directory and the user's runtime directory.
