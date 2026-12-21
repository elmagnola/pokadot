# Pokadot - <1MB Stream Deck 
![Demo](demo.gif)

Put your phone to work! Pokadot is a self-hosted, Stream Deck-style button panel for Android phones plugged into Linux PCs. The power of the linux terminal, hotkeyed on an attractive push-button interface. Wire it up to shell scripts, spice it up with kawaii gifs, add some thocky keyboard sounds. And do it without spending $100+ on single-purpose hardware.

Supports ADB over USB or wireless. Thin by design; all you need is `python`, `python-aiohttp`, `just` and `adb`. Config lives in `~/.config/pokadot`. Binds to 127.0.0.1, so no rogue actors on your phone can grab ahold of your PC. Should be safe, but use at your own risk. Model-generated security report at `docs/SECURITY.md`

Run it raw from `bin/pokadot` or build an Arch release with `packaging/release.sh`
