#!/usr/bin/env bash
set -uo pipefail

# "on" (exit 0) means muted: every capture source is muted, monitors excluded.
# Needs the PulseAudio-compatible server: PipeWire's pipewire-pulse or
# PulseAudio. One pactl call per poll, no per-source round trips.
mapfile -t states < <(pactl list sources | awk '
  /^[[:space:]]+Name: / { name = $2 }
  /^[[:space:]]+Mute: / { if (name !~ /\.monitor$/) print ($2 == "yes" ? "muted" : "unmuted") }
')
[ "${#states[@]}" -gt 0 ] || exit 1
for state in "${states[@]}"; do
  [ "$state" = muted ] || exit 1
done
