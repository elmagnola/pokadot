# Pokadot - <1MB Stream Deck 
![Demo](demo.gif)

Put your phone to work! Pokadot is a self-hosted, Stream Deck-style button panel for Android phones plugged into Linux PCs. The power of the linux terminal, hotkeyed on an attractive push-button interface. Wire it up to shell scripts, spice it up with kawaii gifs, add some thocky keyboard sounds. And do it without spending $100+ on single-purpose hardware.

## Quickstart
`bin/pokadot start` to set up your binary, autostart service and systray icon.

`bin/pokadot uninstall` to remove.

`bin/pokadot --help` for command list.

## Deets
Supports ADB over USB or wireless. Thin by design; all you need is `python`, `python-aiohttp`, `just` and `adb`. Config lives in `~/.config/pokadot`. Binds to 127.0.0.1, so no rogue actors on your phone can grab ahold of your PC. Should be safe, but use at your own risk. Model-generated security report at `docs/SECURITY.md`

Full guide in `docs/GUIDE.md`. Arch build tools in `packaging/`

## Greetz
Clinks - https://github.com/hunvreus/clackety

Thinks - deepseek-v4.1-flash-1214
