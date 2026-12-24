#!/usr/bin/env bash
set -uo pipefail

# Toggle every capture source's mute through pactl; monitors are excluded.
#
# Plasma's `mic_mute` global shortcut is deliberately not used. Its handler
# (kded AudioShortcutsService, component "kmix") records only the devices it
# muted itself in GlobalMuteSourcesMutedDevices (~/.config/plasmaparc) and
# unmutes only those, so a source that was already muted when the shortcut
# engaged stays muted through every later toggle, and any unmute or volume
# change of any source while engaged silently drops the global mute.
#
# Needs the PulseAudio-compatible server: PipeWire's pipewire-pulse or
# PulseAudio.
mapfile -t rows < <(pactl list sources | awk '
  /^[[:space:]]+Name: / { name = $2 }
  /^[[:space:]]+Mute: / { if (name !~ /\.monitor$/) print ($2 == "yes" ? "muted" : "unmuted"), name }
')
[ "${#rows[@]}" -gt 0 ] || exit 0

# Unmute everything when every capture source is muted; otherwise mute all, so
# a half-muted system always converges to muted on the next press.
target=0
for row in "${rows[@]}"; do
  [ "${row%% *}" = unmuted ] && { target=1; break; }
done

for row in "${rows[@]}"; do
  pactl set-source-mute "${row#* }" "$target"
done
