# Pokadot - <1.5MB Stream Deck 
![Demo](demo.gif)

A self-hosted, Stream Deck style push-button hotkey panel for Android phones plugged into Linux PCs. Wire up shell scripts using `just`, spice it up with kawaii gifs, enjoy thocky keyboard sounds. And do so without spending $100+ on single-purpose hardware.

## Quickstart
`./bin/pokadot start` to set up your binary, autostart service and systray icon. Adjust `~/.config/pokadot/config.toml` to build the UI, or point an agent to `docs/BUTTONBUILDER.md` and let it build the UI for you.

`./bin/pokadot pair` once to pair Firefox or Chrome on the phone. The cookie lasts a year; after that, plug in and go.

`~/.config/pokadot/justfile` points to your scripts. Stick those `justfile` IDs in `config.toml` and away you go.

Optional desktop-control examples — GSR screen recording (fullscreen, region, pause/resume), KDE microphone mute and EasyEffects show/hide — live in `examples/desktop/`; see the guide for prerequisites and how to merge them.

`./bin/pokadot uninstall` to remove.

`./bin/pokadot --help` for command list.

## Deets
UI is always hot; reloads automatically.
<~60MB RAM. Python/HTML/CSS webapp for UX configurability.
Supports ADB over USB or wireless (wireless is unencrypted `adb tcpip` transport — see Security in the guide before using it on an insecure network!).
Thin by design; all you need is `python`, `python-aiohttp`, `just` and `adb`.
Config lives in `~/.config/pokadot`.
Binds to 127.0.0.1 and pairs with one browser. Other phone apps, other local users and sandboxed processes can't push your buttons. Model-generated security report at `docs/SECURITY.md`

Full guide in `docs/GUIDE.md`. Arch build tools in `packaging/`

## Greetz
Clinks - https://github.com/hunvreus/clackety

Thinks - https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214

Blinks - https://lospec.com
